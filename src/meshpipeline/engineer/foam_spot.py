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
from meshpipeline.engineer import fix_args as FA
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
#: the least each may be (0: that step left out)
SNAP_LEAST = {"tolerance": 0, "iterations": 1, "feature_iterations": 0, "smoothing": 0}
WHY = {"castellated": "cutting the cells to the part", "snapped": "moving the wall onto the part",
       "layered": "adding the wall layers"}


def of(controls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [c for c in controls or [] if c.get("op") == OP]


def problems(c: dict[str, Any]) -> list[str]:
    """What is wrong with a fix, in words (engineer/controls)."""
    how, out = c.get("how"), []
    if how == "script":
        from meshpipeline.engineer.surface_fix import script_problems
        return script_problems(c)
    if how not in HOWS:
        return ["how: one of " + ", ".join(HOWS)]
    if how in ("cells", "layers"):
        try:
            FA.area(c)
        except ValueError as exc:
            out.append(str(exc))
    if how == "cells" and not (FA.number(c.get("size_mm")) or 0.0) > 0:
        out.append("size_mm above 0: the cells wanted there")
    if how == "layers" and not _whole(c.get("count"), 0):
        out.append("count: the layers wanted there, a whole number (0 for none)")
    if how == "snap":
        for k, least in SNAP_LEAST.items():
            if c.get(k) is not None and not (_whole(c[k], least) if k != "tolerance" else (FA.number(c[k]) or 0.0) > 0):
                out.append(f"{k} {c[k]!r}: " + ("above 0" if k == "tolerance" else f"a whole number, {least} or more"))
        if not any(c.get(k) is not None for k in SNAP):
            out.append("one of " + ", ".join(SNAP))
    return out


def _whole(v: Any, least: int) -> bool:
    n = FA.number(v)
    return n is not None and n == int(n) and n >= least


def level_for(size_mm: float, cell_mm: float) -> int:
    """How many times the wall's cell is halved for cells no larger than the size asked (snappyHexMesh sizes in halvings)."""
    return math.ceil(math.log2(cell_mm / size_mm) - 1e-9)


def _set_now(text: str, word: str) -> float | None:
    """What a setting of an OpenFOAM dictionary (`word value;`) stands at."""
    plain = "\n".join(row.split("//")[0] for row in text.splitlines())
    for said in (x.split() for x in plain.replace("{", ";").replace("}", ";").split(";")):
        if len(said) == 2 and said[0] == word:
            try:
                return float(said[1])
            except ValueError:
                return None
    return None


def wall_there(build: Path, a: dict[str, Any]) -> list[float]:
    """The wall's faces as built in each of these places (m, engineer/foam_spot._area), the middle one's size, mm."""
    import numpy as np
    try:
        with np.load(build / "mesh_facts.npz") as z:
            C, H, O = z["C"] * 1e-3, z["H"], z["O"]
    except (OSError, ValueError, KeyError):
        return []
    on = [np.linalg.norm(C - np.array(s[:3]), axis=1) <= s[3] for s in a["spheres"]] \
        + [np.all((C >= np.minimum(b[:3], b[3:])) & (C <= np.maximum(b[:3], b[3:])), axis=1) for b in a["boxes"]] \
        + [O == f for f in a["faces"]]
    return [float(np.median(H[k])) for k in on if k.any()]


def halved(c: dict[str, Any], built: list[float], got: dict[str, Any]) -> tuple[int, float, str]:
    """(the level a fix's size asks for, the cells it makes in mm, why it would make none finer than the wall's cells there
    as `built`). snappyHexMesh sizes in halvings: the cells come out no larger than asked, and a size nearer to what is there
    than to half of it is no finer one."""
    cell, top, size = float(wall_cell_mm(got) or 0.0), wall_level(got), float(c["size_mm"])
    level = top + level_for(size, cell)
    # (the coarsest of the places: the size must be finer than one. The cells a wall is cut from are never coarser than the
    # case asks everywhere: faces bigger than that were pulled there by the snap, and stay so at that size)
    coarse = max(built)
    there = min(coarse, cell)
    if round(math.log2(cell / size)) > round(math.log2(cell / there)):
        return level, cell / 2 ** (level - top), ""
    pulled = f" (their faces were pulled to {coarse:.3g} mm)" if coarse > there else ""
    return level, cell / 2 ** (level - top), (
        f"the wall's cells there are {there:.3g} mm as built{pulled} and snappyHexMesh sizes in halvings: {size:.3g} mm changes "
        f"nothing, finer means {there / 2:.3g} mm or under")


def before(c: dict[str, Any], was: Path, scene_npz: Path) -> tuple[str, dict[str, Any]]:
    """Why a fix cannot be made as given or would change nothing, known before anything is built ("" when it can), and what
    it reaches."""
    how, spot = str(c.get("how")), read(was) or {}
    if how == "snap":
        try:
            text = (was / "case" / "system" / "snappyHexMeshDict").read_text()
        except OSError:
            text = ""
        now = {k: _set_now(text, w) for k, w in SNAP.items() if c.get(k) is not None}
        if text and all(v is not None and float(c[k]) == v for k, v in now.items()):
            return "the snap ran with exactly these settings already: it would do the same again", {}
        return "", {"over": "the whole wall", "set_now": now}
    if how not in ("cells", "layers"):
        return "", {}
    try:
        got = json.loads((was / "plan.json").read_text(encoding="utf-8")).get("configured") or {}
        a = area_of(c, spot, cell_there(spot) or wall_cell_mm(got) or 0.0)
    except (OSError, json.JSONDecodeError):
        return "", {}
    except ValueError as exc:
        return str(exc), {}
    said: dict[str, Any] = {"reaches": FA.words(a)}
    if off := FA.off_the_wall(a, scene_npz):
        return off, said
    if how == "layers" or not wall_cell_mm(got):
        return "", said
    built = wall_there(was, _metres(a)) or [cell_there(spot) or float(wall_cell_mm(got) or 0.0)]
    _level, size, why = halved(c, built, got)
    return why, {**said, "cells_there_now_mm": _span(built), "cells_will_be_mm": float(f"{size:.4g}")}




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


def groups(points_mm, reach_mm: float) -> list[tuple[list[float], int]]:
    """Places that lie together, as (the middle, how many), most first."""
    return [(at, n) for at, n, _on in _groups(points_mm, reach_mm)]


def _groups(points_mm, reach_mm: float) -> list[tuple[list[float], int, Any]]:
    """The same with which of the places are in each."""
    import numpy as np
    P, of_, k = FA.regions(points_mm, reach_mm)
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


def too_big(o: dict[str, Any]) -> str:
    """A build stopped by the size brake (engines/size_brake's record), in words with its counts."""
    return (f"it was stopped at {int(o.get('cells') or 0):,} cells ({o.get('stage') or 'while meshing'}), far over the "
            f"{int(o.get('budget') or 0):,} it was planned for: coarser cells, or a larger count_target")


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
def area_of(c: dict[str, Any], spot: dict[str, Any], cell_mm: float) -> FA.Area:
    """Where a fix is made: what it names, else round every place the build it goes on from failed at. Every place has its
    radius after this: the one given, else REACH_CELLS of the wall's cells measured there."""
    a = FA.area(c)
    own_ = {tuple(p["at_mm"]): float(p.get("wall_cell_mm") or cell_mm) for p in spot.get("places") or [] if p.get("at_mm")}
    if not a.named():
        a.at = [[float(v) for v in p] for p in spot.get("all_mm") or spot.get("at_mm") or []]
        if not a.at:
            raise ValueError("the build gave no place for this failure, so say where: at_mm with a reach_mm, where (a box, or a "
                             "point with a radius_mm), or faces")
    a.balls, a.at = [*a.balls, *([*p, a.radius or REACH_CELLS * own_.get(tuple(p), cell_mm)] for p in a.at)], []
    return a


def _area(c: dict[str, Any], run_dir: Path, cell_mm: float) -> tuple[dict[str, Any], str]:
    spot = read(Path(run_dir) / "builds" / str(c.get("base") or "")) or {}
    a = area_of(c, spot, cell_there(spot) or cell_mm)
    return _metres(a), FA.words(a)


def _metres(a: FA.Area) -> dict[str, Any]:
    return {"spheres": [[v * 1e-3 for v in b] for b in a.balls], "boxes": [[v * 1e-3 for v in b] for b in a.boxes],
            "faces": [int(f[1:]) for f in a.faces]}


def _span(v: list[float]) -> str:
    lo, hi = f"{min(v):.3g}", f"{max(v):.3g}"
    return lo if lo == hi else f"{lo} to {hi}"


def _volume(a: dict[str, Any]) -> float:
    return sum(4.19 * s[3] ** 3 for s in a["spheres"]) + sum(
        math.prod(abs(b[i + 3] - b[i]) for i in range(3)) for b in a["boxes"])


def on_mesh(out: Path, controls: list[dict[str, Any]], applied: list[dict[str, Any]], walls: list[str], cell_mm: float,
            layers: int) -> None:
    """What each fix made on the last stop came to, measured on the mesh in its area, beside the mesh of that stop when it
    had one."""
    import numpy as np

    from meshpipeline.engineer import fix_measured as FM
    got = of(controls)
    run_dir = out.parent.parent
    for c in got:
        row = next((x for x in applied if x.get("id") == c.get("id")), None)
        if row is None or c.get("base") != got[-1].get("base") or c.get("how") not in ("cells", "layers"):
            continue
        # (the reach of a place with none of its own is as the case took it: the wall's cell at the stop, else the size asked)
        there = read(out.parent / str(c.get("base") or "-")) or {}
        area, _w = _area(c, run_dir, cell_mm or cell_there(there) or float(c.get("size_mm") or 0.0))
        with np.load(run_dir / "scene" / "scene.npz") as z:
            tri = {"X": (z["X"] * 1e-3)[z["T"]], "F": z["F"]}
        n = max(layers, int(c.get("count") or 0), 1)
        now = FM.on_mesh(out / "case", walls, n, area, tri)
        was = out.parent / str(c.get("base") or "-") / "case"
        old = FM.on_mesh(was, walls, n, area, tri) if (was / "constant" / "polyMesh" / "owner").is_file() else {}
        row["measured"] = {"on_the_mesh": now, "on_the_mesh_before": old or "unknown: the build before left no mesh"}
        row["note"] += f". {FM.on_mesh_words(now)}" + (f". Before it: {FM.on_mesh_words(old)}" if old else "")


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
        if bad := problems(c):
            raise RuntimeError("; ".join(bad))
        if how == "script":             # (made already, on the surface this case was written from)
            continue
        if how == "cells":
            a, where = _area(c, run_dir, cell)
            top = wall_level(got)
            was = Path(run_dir) / "builds" / str(c.get("base") or "-")
            built = wall_there(was, a) or [cell_there(read(was) or {}) or cell]
            level, size, why = halved(c, built, got)
            if why:
                raise RuntimeError(why)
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
            said = (f"cells of {size:.3g} mm {where}, for the {float(c['size_mm']):g} mm asked (they were {_span(built)} mm as built; "
                    "snappyHexMesh sizes in halvings, and cuts its cells once: the mesh is made from the start with this in it)")
        elif how == "layers":
            a, where = _area(c, run_dir, cell)
            areas.append({"name": f"fix{k}", "layers": int(float(c["count"])), **a})
            said = f"{int(float(c['count']))} layers {where}, the rest of the wall as it was asked"
        elif how == "snap":
            old = {k_: _set_now(text, w) for k_, w in SNAP.items()}
            for key, word in SNAP.items():
                if c.get(key) is not None:
                    text = ST.valued(text, word, float(c[key]))
            said = ("the wall moved onto the part again with " + ", ".join(
                f"{k_} {float(c[k_]):g}" + (f" (was {old[k_]:g})" if old[k_] is not None else "") for k_ in SNAP if c.get(k_) is not None)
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
    def wall(build: Path, a: dict[str, Any]) -> float | None:
        got = wall_there(build, a)
        return max(got) if got else None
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
        row["note"] += f"; built: wall faces of {now:.3g} mm there (the middle one, at the coarsest of the places)" + (f", {was:.3g} mm before" if was else "")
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
             "Measure the gap, wall or edge there first, and take every length from it", needs=("code",), takes=("at_mm", "reach_mm"))


def step(raw: dict[str, Any]) -> str:
    return WHY.get(str(raw.get("kind")), "making the mesh")


def ways(raw: dict[str, Any]) -> dict[str, Way]:
    """Everything that can be done on this mesher, by contracts/fix_spot's names, at every stop: those of the step that failed
    first, what cannot run at this one with the fact why, each with what was measured of it at such a stop (SEEN). The snap
    and the layers are worked out over the whole wall each time: the stages after the one gone on from are made again
    everywhere."""
    kind = str(raw.get("kind"))
    at, round_ = () if raw.get("at_mm") else ("at_mm|where|faces",), ("at_mm", "reach_mm", "where", "faces")
    layers_did_it = kind == "layered" and not raw.get("crashed")
    unfinished = "" if raw.get("finished_mesh_kept") else "this build left no finished mesh"

    def says(how: str, words: str) -> str:
        return f"{words}. {SEEN[how]}" if layers_did_it or how == "close" else words
    out = {
        "close": Way(says("close", "only the flagged faces themselves are closed onto their neighbours in the finished mesh: no "
                                   "stage is made again, every cell and layer stays. A closing that would leave a worse face "
                                   "is not made"),
                     cannot=unfinished or ("" if raw.get("at_mm") else "the check named no face to close")),
        "as_is": Way("the mesh kept with these faces in it, and the user told how many and where: a solver runs on it, "
                     "less exact there", cannot=unfinished or (
                         "" if raw.get("mesh_is_valid_but_for_skewed_faces") else "it has worse than skewed faces: no solver runs on it")),
        "go_on": Way("nothing changed, from the last good stage: for a run stopped from outside (killed, out of memory). One "
                     "that failed on the mesh itself fails the same way again",
                     cannot="" if raw.get("crashed") else "no stage was cut short: run again unchanged it makes this same mesh"),
        "layers": Way(says("layers", "by count, at the places or on faces, the rest of the wall as asked"), needs=("count", *at),
                      takes=round_, cannot="this mesh has no layers: set_layers gives it some" if raw.get("no_layers") else ""),
        "layer_check": Way(says("layer_check", "the layer stage checks every cell, over the whole wall: where a layer would "
                                               "leave a bad cell it is thinner or left out"),
                           cannot="this mesh has no layers" if raw.get("no_layers") else ""),
        "snap": Way(says("snap", "the wall moved onto the part again, over the whole wall: more takes " + ", ".join(SNAP)
                                 + " (one or more)"), needs=("more",), more=tuple(SNAP)),
        "size": Way(says("size", "at the places, or on faces; the mesh is made from its cells again with it, so finer than the "
                                 "wall_cell_mm built there and the wall_cell_asked_mm"), needs=("size_mm", *at), takes=round_),
        "script": SCRIPT}
    # (the finished mesh and the stage that failed first, then the stages before it, the later ones last)
    order = ["finished", *(["layered", "snapped", "castellated"] if kind not in WHY else [kind]), *reversed(list(WHY))]
    made_in = {"size": HOWS["cells"], **HOWS}
    return {**dict(sorted(out.items(), key=lambda x: order.index(made_in[x[0]]))), "repair": Way()}


def own(a: dict[str, Any], raw: dict[str, Any]) -> dict[str, Any]:
    """Opus's answer as this step's own command."""
    how = str(a["how"])
    if how == "script":
        return {"op": OP, "how": "script", "code": a["code"], **{k: a[k] for k in ("at_mm", "reach_mm") if a.get(k) is not None}}
    if how == "snap":
        return {"op": OP, "how": "snap", **dict(a.get("more") or {})}
    if how in PLAIN:
        return {"op": OP, "how": how}
    return {"op": OP, "how": "cells" if how == "size" else "layers",
            **{k: a[k] for k in ("at_mm", "reach_mm", "where", "faces", "size_mm", "count") if a.get(k) is not None}}
