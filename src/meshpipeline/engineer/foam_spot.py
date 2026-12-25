# Responsibility: A SNAPPYHEXMESH BUILD THAT FAILS OR LEAVES INVALID CELLS AT A SPOT IS FIXED THERE (Areen, 22 Dec): it stops
#   with the place, the faces, the stage that did it and why; Opus says what to change in that area; the next build goes on
#   from the last good stage (castellated or snapped) instead of from nothing.
# Owns: the spot record of a Snappy build (engineer/spot's shape and file), the fixes (HOWS), where each one goes on from,
#   and writing them into the case.
# Boundaries: it decides no fix: the command fix_spot is Opus's. WHAT IS NOT LOCAL, said to Opus: the snap and the
#   layers are worked out over the whole wall each time, so the stages after the one started from are made again
#   everywhere; only the cells, the snap or the layers asked for change in the area.
# Collaborates with: engineer/routes/foam_cfd.SnappyCfd (the build), engines/snappy/stages.py (the kept stages).
from __future__ import annotations

import json
import math
import shutil
from pathlib import Path
from typing import Any

from meshpipeline.contracts.fix_spot import Way
from meshpipeline.engines.snappy.stages import FINISHED

OP, FILE = "fix_spot", "spot.json"
#: what can be changed at a spot, and the stage it is made in (script: the triangles it reads, engineer/surface_fix)
HOWS = {"script": "castellated", "cells": "castellated", "snap": "snapped", "layers": "layered", "layer_check": "layered",
        "go_on": "layered", "close": "finished", "as_is": "finished"}
#: what can be asked with no setting of its own
PLAIN = ("layer_check", "go_on", "close", "as_is")
#: an area with no size given reaches this many of the wall cells measured there round each place
REACH_CELLS = 5.0
#: bad cells within this many wall cells of each other are one spot
JOIN_CELLS = 6.0
#: the places written into one line of words, the biggest first (the rest are counted)
TOLD_PLACES = 6
#: the places of a stop kept for a script
MOST_PLACES = 500
#: the snap's settings Opus may set, with the case's word for each
SNAP = {"tolerance": "tolerance", "iterations": "nSolveIter", "feature_iterations": "nFeatureSnapIter",
        "smoothing": "nSmoothPatch"}
WHY = {"castellated": "cutting the cells to the part", "snapped": "moving the wall onto the part",
       "layered": "adding the wall layers"}


def of(controls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [c for c in controls or [] if c.get("op") == OP]


def wrong(c: dict[str, Any]) -> str:
    """What is missing from a fix, '' when it can be made (engineer/controls)."""
    def num(k: str) -> float:
        try:
            return float(c.get(k))  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return float("nan")
    how = c.get("how")
    if how not in HOWS:
        return "how: one of " + ", ".join(HOWS)
    if how == "cells" and not num("size_mm") > 0:
        return "size_mm above 0: the cells wanted there"
    if how == "layers" and not num("count") >= 0:
        return "count: the layers wanted there (0 for none)"
    if how == "snap" and not any(num(k) > 0 for k in SNAP):
        return "one of " + ", ".join(SNAP) + " above 0"
    return ""


def problems(c: dict[str, Any]) -> list[str]:
    """What is wrong with a fix, in words (engineer/controls)."""
    if c.get("how") == "script":
        from meshpipeline.engineer.surface_fix import script_problems
        return script_problems(c)
    return [said] if (said := wrong(c)) else []


def read(folder: Path) -> dict[str, Any] | None:
    try:
        return json.loads((Path(folder) / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


# ------------------------------------------------------------------------------------------------- where it failed
def _to_triangles(p, A, B, C):
    """How far a place is from each triangle (Ericson's closest point, all at once)."""
    import numpy as np
    ab, ac, ap = B - A, C - A, p - A
    d1, d2 = (ab * ap).sum(1), (ac * ap).sum(1)
    d3, d4 = (ab * (p - B)).sum(1), (ac * (p - B)).sum(1)
    d5, d6 = (ab * (p - C)).sum(1), (ac * (p - C)).sum(1)
    va, vb, vc = d3 * d6 - d5 * d4, d5 * d2 - d1 * d6, d1 * d4 - d3 * d2
    with np.errstate(divide="ignore", invalid="ignore"):
        s = va + vb + vc
        q = A + ab * np.nan_to_num(vb / s)[:, None] + ac * np.nan_to_num(vc / s)[:, None]
        for on, at in ((((va <= 0) & (d4 - d3 >= 0) & (d5 - d6 >= 0)),
                        B + np.nan_to_num((d4 - d3) / ((d4 - d3) + (d5 - d6)))[:, None] * (C - B)),
                       (((vb <= 0) & (d2 >= 0) & (d6 <= 0)), A + np.nan_to_num(d2 / (d2 - d6))[:, None] * ac),
                       (((vc <= 0) & (d1 >= 0) & (d3 <= 0)), A + np.nan_to_num(d1 / (d1 - d3))[:, None] * ab),
                       (((d6 >= 0) & (d5 <= d6)), C), (((d3 >= 0) & (d4 <= d3)), B), (((d1 <= 0) & (d2 <= 0)), A)):
            q = np.where(on[:, None], at, q)
    return np.linalg.norm(q - p, axis=1)


def faces_near(at_mm, scene_npz: Path, reach_mm: float) -> list[int]:
    """The CAD faces within reach of a place, nearest first; the nearest one when none is."""
    import numpy as np
    with np.load(scene_npz) as z:
        X, T, F = z["X"], z["T"], z["F"]
    d = _to_triangles(np.asarray(at_mm, dtype=float), X[T[:, 0]], X[T[:, 1]], X[T[:, 2]])
    best: dict[int, float] = {}
    for f, x in zip(F[np.argsort(d)], np.sort(d), strict=True):
        if x > reach_mm and best:
            break
        best.setdefault(int(f), float(x))
    return list(best)


def edge_there(points_mm, scene_npz: Path) -> float | None:
    """The part's own triangles at these places: the middle of their shortest edges, mm. The measure of a place on a mesher
    that gives no cell size of its own."""
    import numpy as np
    at = np.asarray(points_mm, dtype=float).reshape(-1, 3)
    if not len(at):
        return None
    with np.load(scene_npz) as z:
        P = z["X"][z["T"]]
    short = np.linalg.norm(P - np.roll(P, -1, axis=1), axis=2).min(axis=1)
    near = [short[int(_to_triangles(p, P[:, 0], P[:, 1], P[:, 2]).argmin())] for p in at[::max(1, len(at) // 50)]]
    return float(np.median(near)) or None


def _grouped(points_mm, reach_mm: float):
    """(the places as rows, the group each is in, how many groups): places within reach of each other, one to the next."""
    import numpy as np
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    from scipy.spatial import cKDTree
    P = np.asarray(points_mm, dtype=float).reshape(-1, 3)
    if not len(P):
        return P, np.zeros(0, dtype=int), 0
    near = cKDTree(P).query_pairs(reach_mm, output_type="ndarray")
    k, of_ = connected_components(coo_matrix((np.ones(len(near)), (near[:, 0], near[:, 1])), shape=(len(P), len(P))),
                                  directed=False)
    return P, of_, int(k)


def groups(points_mm, reach_mm: float) -> list[tuple[list[float], int]]:
    """Places that lie together, as (the middle, how many), most first."""
    return [(at, n) for at, n, _on in _groups(points_mm, reach_mm)]


def _groups(points_mm, reach_mm: float) -> list[tuple[list[float], int, Any]]:
    """The same with which of the places are in each."""
    import numpy as np
    P, of_, k = _grouped(points_mm, reach_mm)
    if not k:
        return []
    n = np.bincount(of_, minlength=k)
    mid = np.stack([np.bincount(of_, weights=P[:, i], minlength=k) / n for i in range(3)], axis=1)
    order = np.argsort(of_, kind="stable")
    on = np.split(order, np.cumsum(n)[:-1])
    return [([round(float(v), 4) for v in mid[g]], int(n[g]), on[g]) for g in np.argsort(-n, kind="stable")]


def wall_level(got: dict[str, Any]) -> int:
    """The finest level the case asks for along the wall (through a part, the band along it is one finer)."""
    return max(int(got["surface_level"][1]), int(got.get("near_band_level") or 0))


def wall_cell_mm(got: dict[str, Any]) -> float | None:
    """The wall's cell as the case was written."""
    try:
        base = min((got["domain_max"][i] - got["domain_min"][i]) / got["divisions"][i] for i in range(3))
        return float(base) / 2 ** wall_level(got) * 1e3
    except (KeyError, TypeError, IndexError, ZeroDivisionError):
        return None


def wall_cells_at(arrays: Path, points_mm, near_mm: float) -> list[float]:
    """The wall's cell as built at each of these places: the middle size of the wall faces within `near_mm` of it (the
    nearest one where none lies so close), from the build's own measured wall. [] when it was not measured."""
    import numpy as np
    from scipy.spatial import cKDTree
    try:
        with np.load(arrays) as z:
            C, H = z["C"], z["H"]
    except (OSError, ValueError, KeyError):
        return []
    if not len(C) or not len(points_mm):
        return []
    tree, P = cKDTree(C), np.asarray(points_mm, dtype=float).reshape(-1, 3)
    return [float(np.median(H[on])) if on else float(H[k])
            for on, k in zip(tree.query_ball_point(P, near_mm), tree.query(P)[1], strict=True)]


def cell_there(spot: dict[str, Any]) -> float | None:
    """The wall's cell at a stop: the one measured there, else (nothing was built to measure) the one asked for, else the
    part's own triangles there."""
    got = spot.get("wall_cell_there_mm") or spot.get("wall_cell_asked_mm") or spot.get("triangles_there_mm")
    return float(got) if got else None


def say(out: Path, *, why: str, kind: str, scene: dict[str, Any], scene_npz: Path, cell_mm: float | None,
        points_mm=(), count: int = 0, stages: list[str] | None = None, **more: Any) -> dict[str, Any]:
    """The spot written beside the build, in the shape every route's has (engineer/spot). `cell_mm`: the wall's cell as
    the case asked for it; the one built is measured at each place, where the build's wall was measured."""
    import numpy as np
    arrays, edge = Path(out) / "mesh_facts.npz", None if cell_mm else edge_there(points_mm, scene_npz)
    built = wall_cells_at(arrays, points_mm, float(cell_mm)) if cell_mm else []
    there = float(np.median(built)) if built else None
    cell = float(there or cell_mm or edge or 0.0)
    got = _groups(points_mm, JOIN_CELLS * cell)
    each = [float(np.median(np.asarray(built)[on])) for _at, _n, on in got] if built else []
    faces: list[int] = []
    for at, _n, _on in got:
        faces += [f for f in faces_near(at, scene_npz, 2.0 * cell) if f not in faces]
    rows = {str(f.get("id")): f for f in scene.get("faces") or []}
    ids = [f"F{f}" for f in faces]
    rec = {"why": why, "kind": kind, "count": int(count), "faces": ids,
           "parts": sorted({str(p) for i in ids for p in (rows.get(i) or {}).get("parts") or []}),
           "at_mm": [g[0] for g in got],
           "places": [{"at_mm": g[0], "how_many": g[1], **({"wall_cell_mm": float(f"{each[i]:.4g}")} if each else {})}
                      for i, g in enumerate(got)],
           "they_touch_in_the_cad": False, "surface_kept": bool(stages), "stages_kept": list(stages or []),
           **({"wall_cell_there_mm": float(f"{there:.4g}")} if there else {}),
           **({"wall_cell_asked_mm": float(f"{cell_mm:.4g}")} if cell_mm else {}),
           **({"triangles_there_mm": float(f"{edge:.4g}")} if edge else {}), **more,
           # (every place, for a script; not told: engineer/session)
           "all_mm": [[round(float(v), 5) for v in p] for p in points_mm[::max(1, len(points_mm) // MOST_PLACES)]]}
    (Path(out) / FILE).write_text(json.dumps(rec), encoding="utf-8")
    return rec


# ------------------------------------------------------------------------------------------------- where to go on from
def _plain(rows: list[dict[str, Any]]) -> str:
    return json.dumps([{k: v for k, v in c.items() if k not in ("id", "note", "base")} for c in rows], sort_keys=True)


def _upstream(controls: list[dict[str, Any]], stage: str) -> tuple[str, str]:
    """Everything a stage's mesh was made from: the commands, and the fixes made in it or before it."""
    from meshpipeline.engines.snappy.stages import STAGES
    upto = STAGES[:STAGES.index(stage) + 1] if stage in STAGES else STAGES
    return (_plain([c for c in controls if c.get("op") != OP]),
            _plain([c for c in of(controls) if HOWS.get(str(c.get("how"))) in upto]))


def start_of(run_dir: Path, controls: list[dict[str, Any]]) -> tuple[str, Path | None]:
    """The last stage a build before this one kept that holds everything asked for up to it, and that build's case;
    ("", None) when the mesh is made from the start. A fix to the finished mesh alone goes on from that mesh."""
    fixes = of(controls)
    for stage in ((FINISHED,) if any(HOWS.get(str(c.get("how"))) == FINISHED for c in fixes) else ()) \
            + (("snapped", "castellated") if fixes else ()):
        case = _keeps(run_dir, controls, stage)
        if case is not None:
            return stage, case
    return "", None


def stages_kept(run_dir: Path, controls: list[dict[str, Any]]) -> list[str]:
    """The good stages of these commands some build of this run still holds."""
    return [s for s in ("castellated", "snapped") if _keeps(run_dir, controls, s) is not None]


def _keeps(run_dir: Path, controls: list[dict[str, Any]], stage: str) -> Path | None:
    """The newest build's case that holds this stage made from the same commands."""
    rows = []
    for f in (Path(run_dir) / "builds").glob("*/plan.json"):
        try:
            rows.append((f.stat().st_mtime, f.parent / "case", json.loads(f.read_text())["controls"]))
        except (OSError, ValueError, KeyError):
            continue
    want = _upstream(controls, stage)
    for _t, case, was in sorted(rows, key=lambda r: -r[0]):
        there = (case.parent / "mesh_facts.npz", case / "constant" / "polyMesh" / "owner") if stage == FINISHED else \
            (case / "snappy_stages" / f"{stage}.tgz",)
        if all(f.is_file() for f in there) and _upstream(was, stage) == want:
            return case
    return None


# ------------------------------------------------------------------------------------------------- the fixes
def _area(c: dict[str, Any], run_dir: Path, cell_mm: float) -> tuple[dict[str, Any], str]:
    """Where a fix is made: its own faces and regions, else round the places the build it goes on from failed at."""
    from meshpipeline.engineer.routes.hexcore import _region_m
    out: dict[str, Any] = {"spheres": [], "boxes": [], "faces": []}
    faces = [str(f) for f in c.get("faces") or []]
    for w in c.get("where") or []:
        if isinstance(w, dict):
            got = _region_m(w) or {}
            if got.get("sphere"):
                out["spheres"].append(got["sphere"])
            elif got.get("box"):
                out["boxes"].append(got["box"])
            else:
                raise RuntimeError("where: a box, or a point with a radius_mm")
        else:
            faces.append(str(w))
    out["faces"] = [int(f[1:]) for f in faces if f[:1] == "F" and f[1:].isdigit()]
    if any(out.values()):
        n = len(out["spheres"]) + len(out["boxes"])
        return out, " and ".join([f"on {', '.join(faces)}"] * bool(out["faces"]) + [f"in {n} region(s)"] * bool(n))
    spot = read(Path(run_dir) / "builds" / str(c.get("base") or "")) or {}
    all_of = cell_there(spot) or cell_mm
    own_ = {tuple(p["at_mm"]): float(p.get("wall_cell_mm") or all_of) for p in spot.get("places") or [] if p.get("at_mm")}
    reach = [float(c.get("radius_mm") or REACH_CELLS * own_.get(tuple(p), all_of)) for p in spot.get("at_mm") or []]
    out["spheres"] = [[*(v * 1e-3 for v in p), r * 1e-3] for p, r in zip(spot.get("at_mm") or [], reach, strict=True)]
    if not out["spheres"]:
        raise RuntimeError("the build gave no place for this failure: say where (faces, or a point with a radius_mm)")
    return out, f"within {_span(reach)} mm of the {len(out['spheres'])} place(s) it failed at"


def _span(v: list[float]) -> str:
    lo, hi = f"{min(v):.3g}", f"{max(v):.3g}"
    return lo if lo == hi else f"{lo} to {hi}"


def _volume(a: dict[str, Any]) -> float:
    return sum(4.19 * s[3] ** 3 for s in a["spheres"]) + sum(
        math.prod(abs(b[i + 3] - b[i]) for i in range(3)) for b in a["boxes"])


def write(case: Path, run_dir: Path, controls: list[dict[str, Any]], got: dict[str, Any], scene_npz: Path,
          applied: list[dict[str, Any]], notes: list[str]) -> None:
    """Every fix into the case just written, and the stage it goes on from beside it (engines/snappy/stages.PLAN)."""
    import numpy as np

    from meshpipeline.engines.snappy import stages as ST
    fixes = of(controls)
    if not fixes:
        return
    cell = wall_cell_mm(got)
    if cell is None:
        raise RuntimeError("the wall cell of this case is not known")
    f = case / "system" / "snappyHexMeshDict"
    text, areas = f.read_text(), []
    with np.load(scene_npz) as z:
        X, T, F = z["X"] * 1e-3, z["T"], z["F"]
    for k, c in enumerate(fixes):
        how, said = str(c.get("how")), ""
        if bad := wrong(c):
            raise RuntimeError(bad)
        if how == "script":             # (made already, on the surface this case was written from)
            continue
        if how == "cells":
            a, where = _area(c, run_dir, cell)
            top = wall_level(got)
            was = read(Path(run_dir) / "builds" / str(c.get("base") or "")) or {}
            built = [float(p["wall_cell_mm"]) for p in was.get("places") or [] if p.get("wall_cell_mm")] \
                or [cell_there(was) or cell]
            level = top + round(math.log2(cell / float(c["size_mm"])))
            # (the coarsest of the places: the size must be finer than one. The cells a wall is cut from are never coarser
            # than the case asks everywhere: faces bigger than that were pulled there by the snap, and stay so at that size)
            coarse = max(built)
            there = min(coarse, cell)
            if level <= top + round(math.log2(cell / there)):
                pulled = f" (their faces were pulled to {coarse:.3g} mm)" if coarse > there else ""
                raise RuntimeError(f"the wall's cells there are {there:.3g} mm as built{pulled} and snappyHexMesh sizes in "
                                   f"halvings: {float(c['size_mm']):.3g} mm changes nothing, finer means {there / 2:.3g} mm or "
                                   "under")
            size = cell / 2 ** (level - top)
            geo, reg = "", ""
            for j, s in enumerate(a["spheres"]):
                geo += f" fix{k}s{j} {{ type searchableSphere; centre ({s[0]:.9g} {s[1]:.9g} {s[2]:.9g}); radius {s[3]:.6g}; }}"
                reg += f" fix{k}s{j} {{ mode inside; levels ((1e15 {level})); }}"
            for j, b in enumerate(a["boxes"]):
                lo, hi = [min(b[i], b[i + 3]) for i in range(3)], [max(b[i], b[i + 3]) for i in range(3)]
                geo += (f" fix{k}b{j} {{ type searchableBox; min ({lo[0]:.9g} {lo[1]:.9g} {lo[2]:.9g}); "
                        f"max ({hi[0]:.9g} {hi[1]:.9g} {hi[2]:.9g}); }}")
                reg += f" fix{k}b{j} {{ mode inside; levels ((1e15 {level})); }}"
            grow = 1.5 * _volume(a) / (size * 1e-3) ** 3
            if a["faces"]:
                from meshpipeline.cad.stl_io import write_stl_binary
                tri = X[T[np.isin(F, a["faces"])]]
                write_stl_binary(case / "constant" / "triSurface" / f"fix{k}.stl", tri)
                geo += f" fix{k}.stl {{ type triSurfaceMesh; name fix{k}f; }}"
                reg += f" fix{k}f {{ mode distance; levels (({4 * size * 1e-3:.6g} {level})); }}"
                area = float(np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1).sum()) / 2
                grow += 8.0 * area / (size * 1e-3) ** 2
            text = ST.refined(text, geometry=geo, regions=reg, more_cells=grow, finer=max(level - top, 0))
            from meshpipeline.engines.size_brake import PLAN_CELLS_FILE
            plan = case / PLAN_CELLS_FILE
            if plan.exists():
                rec = json.loads(plan.read_text())
                plan.write_text(json.dumps({**rec, "plan_cells": int(rec.get("plan_cells") or 0) + int(grow)}))
            said = (f"cells of {size:.3g} mm {where} (they were {_span(built)} mm as built; snappyHexMesh sizes in halvings, and "
                    "cuts its cells once: the mesh is made from the start with this in it)")
        elif how == "layers":
            a, where = _area(c, run_dir, cell)
            areas.append({"name": f"fix{k}", "layers": int(float(c["count"])), **a})
            said = f"{int(float(c['count']))} layers {where}, the rest of the wall as it was asked"
        elif how == "snap":
            for key, word in SNAP.items():
                if c.get(key):
                    v = float(c[key])
                    text = ST.valued(text, word, v if key == "tolerance" else int(v))
            said = ("the wall moved onto the part again with " + ", ".join(f"{k_} {c[k_]}" for k_ in SNAP if c.get(k_))
                    + " (snappyHexMesh snaps the whole wall at once: this is not only at the spot)")
        elif how == "go_on":
            said = "nothing changed: the stage that was stopped made again"
        elif how == "close":
            said = "the faces OpenFOAM's check flags closed onto their neighbours in the finished mesh"
        elif how == "as_is":
            said = "the mesh kept as it is, its flagged faces with it"
        else:
            said = ("the layer stage checks every cell it makes (snappyHexMesh's strict bars), over the whole wall: "
                    "where a layer would leave a bad cell it is made thinner or left out")
        applied.append({"id": c.get("id"), "op": OP, "how": how, "done": True, "note": said})
    f.write_text(text)
    stage, base = start_of(run_dir, controls)
    plan_: dict[str, Any] = {"from": stage, "areas": [] if stage == FINISHED else areas,
                             "close": any(c.get("how") == "close" for c in fixes)}
    if stage == FINISHED and base is not None:
        ST.keep_finished(base, case)
        ST.write_record(case, **{k: v for k, v in ST.record_of(base).items() if k != "stages"})
        notes.append("gone on from the finished mesh of the build before: none of its stages was made again")
    elif base is not None:
        dst = case / ST.KEPT
        dst.mkdir(exist_ok=True)
        for s in ST.STAGES[:ST.STAGES.index(stage) + 1]:
            src = base / ST.KEPT / f"{s}.tgz"
            if src.is_file() and s == stage:
                shutil.copy2(src, dst / src.name)
        ST.write_record(case, **ST.record_of(base))
        notes.append(f"gone on from the {stage} mesh of the build before; only the stages after it were made again")
    else:
        notes.append("made from the start with the fixes in it: they change the cells before anything that was kept")
    if any(a["faces"] for a in areas):
        np.savez(case / ST.FACES, X=X, T=T, F=F)
    (case / ST.PLAN).write_text(json.dumps(plan_))


def cells_built(run_dir: Path, out: Path, controls: list[dict[str, Any]], applied: list[dict[str, Any]]) -> bool:
    """What finer cells at a spot came to, on each such row: the middle size of the wall faces in that area, now and in the
    build it was made from. Done only when that is the size asked, to the nearest halving. True when a row was told."""
    import numpy as np

    def wall(build: Path, a: dict[str, Any]) -> float | None:
        try:
            with np.load(build / "mesh_facts.npz") as z:
                C, H, O = z["C"] * 1e-3, z["H"], z["O"]
        except (OSError, ValueError, KeyError):
            return None
        on = np.isin(O, a["faces"])
        for s in a["spheres"]:
            on |= np.linalg.norm(C - np.array(s[:3]), axis=1) <= s[3]
        for b in a["boxes"]:
            on |= np.all((C >= np.minimum(b[:3], b[3:])) & (C <= np.maximum(b[:3], b[3:])), axis=1)
        return float(np.median(H[on])) if on.any() else None
    told = False
    for c in of(controls):
        row = next((r for r in applied if r.get("op") == OP and r.get("how") == "cells" and r.get("id") == c.get("id")), None)
        if c.get("how") != "cells" or row is None:
            continue
        builds = Path(run_dir) / "builds"
        a, _where = _area(c, run_dir, cell_there(read(builds / str(c.get("base") or "")) or {}) or 0.0)
        now, was = wall(Path(out), a), wall(builds / str(c.get("base") or ""), a)
        if now is None:
            continue
        told = True
        row["built"] = {"wall_cell_mm": float(f"{now:.3g}"), **({"before_mm": float(f"{was:.3g}")} if was else {})}
        row["note"] += f"; built: wall faces of {now:.3g} mm there (the middle one)" + (f", {was:.3g} mm before" if was else "")
        row["done"] = abs(math.log2(now / float(c["size_mm"]))) <= 0.5 or now < float(c["size_mm"])
    return told


# ------------------------------------------------------------------------------------------------- what Opus is offered here
#: WHAT WAS MEASURED (lab, 22 Dec: real parts, 1 to 5 million cells), told beside the way it is about: evidence for Opus to
#: weigh against this stop, not an order to follow. Two kinds of layer faults: cells folded where two bodies touch, and
#: skewed faces round the rim of an inlet, inside a part
SEEN = {
    "close": "Measured: round three parts every flagged face went, whichever stage had made it, in under half the time of the whole "
             "mesh, and points moved by less than one cell there; round an inlet's rim inside a part 51 of 69 stayed",
    "layers": "Measured: where two bodies touch, none within 5 cells of the places cleared the folded cells and kept the layers "
              "everywhere else (one layer moved the fault beside it; faces the snap had left skewed stayed). Round an inlet's rim, "
              "none within 5 cells left 31 of 69 skewed faces, at the edge of that area; none on the faces named there left no "
              "fault",
    "layer_check": "Measured: it cleared the folded cells and left out 1 to 2 % of the layers elsewhere; round the inlet's rim 4 of "
                   "69 stayed, and 10 % of the layers were left out",
    "size": "Measured: cells half as big left fewer faults (4 of 10 where bodies touch, 53 of 69 round the rim), at new places "
            "beside the old ones",
    "snap": "Measured where bodies touch, against faults the layers made: more iterations left more bad cells, at more places, and "
            "took longest",
}
SCRIPT = Way("the triangles the mesher is given: NODES (mm), TRIANGLES, PATCH (each triangle's; PATCHES their names), SPOT (at_mm: "
             "every place, reach_mm), PART (the CAD file, for gmsh; times PART_TO_MM for mm: a face the triangles lack is only there), np; scipy "
             "can be imported. Change them and leave NODES, TRIANGLES, PATCH. Taken only when "
             "nothing moved farther than reach_mm from the places (at_mm and reach_mm say where else) and no edge was opened. The nodes "
             "there: from scipy.spatial import cKDTree; near = cKDTree(np.array(SPOT['at_mm'])).query(NODES)[0] < SPOT['reach_mm']. "
             "Measure the gap, wall or edge there first, and take every length from it", needs=("code",))


def step(raw: dict[str, Any]) -> str:
    return WHY.get(str(raw.get("kind")), "making the mesh")


def ways(raw: dict[str, Any]) -> dict[str, Way]:
    """What can be done at this stop, by contracts/fix_spot's names, each with what was measured of it at such a stop (SEEN).
    The snap and the layers are worked out over the whole wall each time: the stages after the one gone on from are made
    again everywhere."""
    kind = str(raw.get("kind"))
    at = () if raw.get("at_mm") else ("at_mm|faces",)
    layers_did_it = kind == "layered" and not raw.get("crashed")

    def says(how: str, words: str) -> str:
        return f"{words}. {SEEN[how]}" if layers_did_it or how == "close" else words
    out = {}
    if raw.get("finished_mesh_kept") and raw.get("at_mm"):
        out["close"] = Way(says("close", "only the flagged faces themselves are closed onto their neighbours in the finished mesh: no "
                                         "stage is made again, every cell and layer stays. A closing that would leave a worse face "
                                         "is not made"))
    if raw.get("crashed"):
        out["go_on"] = Way("nothing changed, from the last good stage: for a run stopped from outside (killed, out of memory). One "
                           "that failed on the mesh itself fails the same way again")
    if kind == "layered":
        out["layers"] = Way(says("layers", "by count, at the places or on faces, the rest of the wall as asked"), needs=("count", *at))
        out["layer_check"] = Way(says("layer_check", "the layer stage checks every cell, over the whole wall: where a layer would "
                                                     "leave a bad cell it is thinner or left out"))
    out["size"] = Way(says("size", "at the places, or on faces; the mesh is made from its cells again with it, so finer than the "
                                   "wall_cell_mm built there and the wall_cell_asked_mm"), needs=("size_mm", *at))
    if kind in ("snapped", "layered"):
        out["snap"] = Way(says("snap", "the wall moved onto the part again, over the whole wall: more takes " + ", ".join(SNAP)
                                       + " (one or more)"), needs=("more",))
    if raw.get("mesh_is_valid_but_for_skewed_faces"):
        out["as_is"] = Way("the mesh kept with these faces in it, and the user told how many and where: a solver runs on it, "
                           "less exact there")
    return {**out, "repair": Way(), "script": SCRIPT}


def where_of(a: dict[str, Any]) -> dict[str, Any]:
    """Opus's places in this module's own words."""
    reach = a.get("reach_mm")
    if a.get("at_mm") and reach:
        return {"where": [{"point": list(p), "radius_mm": reach} for p in a["at_mm"]]}
    if a.get("at_mm"):
        raise ValueError("at_mm: say how far round it too, reach_mm")
    return {**({"faces": list(a["faces"])} if a.get("faces") else {}), **({"radius_mm": reach} if reach else {})}


def own(a: dict[str, Any], raw: dict[str, Any]) -> dict[str, Any]:
    """Opus's answer as this step's own command."""
    how = str(a["how"])
    if how == "script":
        return {"op": OP, "how": "script", "code": a["code"], **{k: a[k] for k in ("at_mm", "reach_mm") if a.get(k) is not None}}
    if how == "snap":
        more = dict(a.get("more") or {})
        if odd := sorted(set(more) - set(SNAP)):
            raise ValueError(f"more: {', '.join(odd)} is not one of {', '.join(SNAP)}")
        return {"op": OP, "how": "snap", **more}
    if how in PLAIN:
        return {"op": OP, "how": how}
    return {"op": OP, "how": "cells" if how == "size" else "layers", **where_of(a),
            **{k: a[k] for k in ("size_mm", "count") if a.get(k) is not None}}
