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

OP, FILE = "fix_spot", "spot.json"
#: what can be changed at a spot, and the stage it is made in (no name shared with engineer/spot.HOWS: one tool, two routes)
HOWS = {"cells": "castellated", "snap": "snapped", "layers": "layered", "layer_check": "layered"}
#: an area with no size given reaches this many wall cells round each place
REACH_CELLS = 5.0
#: bad cells within this many wall cells of each other are one spot
JOIN_CELLS = 6.0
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
    return [said] if (said := wrong(c)) else []


def no_progress(stops: list[dict[str, Any]]) -> int:
    """How many fixes in a row, up to the last stop, left the same stage failing on the same faces with no fewer bad
    cells (`stops`: oldest first)."""
    n = 0
    for was, now in zip(reversed(stops[:-1]), reversed(stops[1:]), strict=True):
        if was.get("kind") != now.get("kind") or set(was.get("faces") or []) != set(now.get("faces") or []) \
                or int(now.get("count") or 0) < int(was.get("count") or 0):
            break
        n += 1
    return n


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


def groups(points_mm, reach_mm: float) -> list[tuple[list[float], int]]:
    """Places that lie together, as (the middle, how many), most first."""
    import numpy as np
    left = np.asarray(points_mm, dtype=float).reshape(-1, 3)
    out = []
    while len(left):
        on = np.zeros(len(left), dtype=bool)
        on[0] = True
        while True:
            d = np.linalg.norm(left[:, None] - left[on][None], axis=2).min(axis=1) <= reach_mm
            if (d == on).all():
                break
            on = d
        out.append(([round(float(v), 4) for v in left[on].mean(axis=0)], int(on.sum())))
        left = left[~on]
    return sorted(out, key=lambda g: -g[1])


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


def say(out: Path, *, why: str, kind: str, scene: dict[str, Any], scene_npz: Path, cell_mm: float | None,
        points_mm=(), count: int = 0, stages: list[str] | None = None) -> dict[str, Any]:
    """The spot written beside the build, in the shape every route's has (engineer/spot)."""
    cell = float(cell_mm or 1.0)
    got = groups(points_mm, JOIN_CELLS * cell) if len(points_mm) else []
    faces: list[int] = []
    for at, _n in got[:6]:
        faces += [f for f in faces_near(at, scene_npz, 2.0 * cell) if f not in faces]
    rows = {str(f.get("id")): f for f in scene.get("faces") or []}
    ids = [f"F{f}" for f in faces]
    rec = {"why": why, "kind": kind, "count": int(count), "faces": ids,
           "parts": sorted({str(p) for i in ids for p in (rows.get(i) or {}).get("parts") or []}),
           "at_mm": [g[0] for g in got[:6]], "how_many_at_each": [g[1] for g in got[:6]], "spots": len(got),
           "they_touch_in_the_cad": False, "surface_kept": bool(stages), "stages_kept": list(stages or []),
           **({"wall_cell_there_mm": float(f"{cell_mm:.4g}")} if cell_mm else {})}
    (Path(out) / FILE).write_text(json.dumps(rec), encoding="utf-8")
    return rec


# ------------------------------------------------------------------------------------------------- where to go on from
def _plain(rows: list[dict[str, Any]]) -> str:
    return json.dumps([{k: v for k, v in c.items() if k not in ("id", "note", "base")} for c in rows], sort_keys=True)


def _upstream(controls: list[dict[str, Any]], stage: str) -> tuple[str, str]:
    """Everything a stage's mesh was made from: the commands, and the fixes made in it or before it."""
    from meshpipeline.engines.snappy.stages import STAGES
    upto = STAGES[:STAGES.index(stage) + 1]
    return (_plain([c for c in controls if c.get("op") != OP]),
            _plain([c for c in of(controls) if HOWS.get(str(c.get("how"))) in upto]))


def start_of(run_dir: Path, controls: list[dict[str, Any]]) -> tuple[str, Path | None]:
    """The last stage a build before this one kept that holds everything asked for up to it, and that build's case;
    ("", None) when the mesh is made from the start."""
    if not of(controls):
        return "", None
    rows = []
    for f in (Path(run_dir) / "builds").glob("*/plan.json"):
        try:
            rows.append((f.stat().st_mtime, f.parent / "case", json.loads(f.read_text())["controls"]))
        except (OSError, ValueError, KeyError):
            continue
    for stage in ("snapped", "castellated"):
        want = _upstream(controls, stage)
        for _t, case, was in sorted(rows, key=lambda r: -r[0]):
            if (case / "snappy_stages" / f"{stage}.tgz").is_file() and _upstream(was, stage) == want:
                return stage, case
    return "", None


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
    r = float(c.get("radius_mm") or REACH_CELLS * cell_mm)
    out["spheres"] = [[*(v * 1e-3 for v in p), r * 1e-3] for p in spot.get("at_mm") or []]
    if not out["spheres"]:
        raise RuntimeError("the build gave no place for this failure: say where (faces, or a point with a radius_mm)")
    return out, f"within {r:.3g} mm of the {len(out['spheres'])} place(s) it failed at"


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
        if how == "cells":
            a, where = _area(c, run_dir, cell)
            top = wall_level(got)
            level = max(top + 1, top + round(math.log2(cell / float(c["size_mm"]))))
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
            text = ST.refined(text, geometry=geo, regions=reg, more_cells=grow, finer=level - top)
            from meshpipeline.engines.size_brake import PLAN_CELLS_FILE
            plan = case / PLAN_CELLS_FILE
            if plan.exists():
                rec = json.loads(plan.read_text())
                plan.write_text(json.dumps({**rec, "plan_cells": int(rec.get("plan_cells") or 0) + int(grow)}))
            said = (f"cells of {size:.3g} mm {where} (the wall's are {cell:.3g} mm; snappyHexMesh sizes in halvings, and "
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
        else:
            said = ("the layer stage checks every cell it makes (snappyHexMesh's strict bars), over the whole wall: "
                    "where a layer would leave a bad cell it is made thinner or left out")
        applied.append({"id": c.get("id"), "op": OP, "done": True, "note": said})
    f.write_text(text)
    stage, base = start_of(run_dir, controls)
    plan_: dict[str, Any] = {"from": stage, "areas": areas}
    if base is not None:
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
