# Responsibility: OPUS FIXES A HEX CORE BUILD WHERE IT STOPPED (Areen, 22 Dec): what it is told of the spot, its fixes
#   (the command fix_spot), and the next build going on from the wall and the cubes the stopped one had made.
# Owns: the fixes of the layers, the fill and the join (HOWS), their check, the case a fixed build starts from.
# Boundaries: the engineer's side. The mesher does what is asked (engines/bodyfit/spot_fill); no fix is chosen here.
# Collaborates with: engineer/routes/hexcore.py (the build), engineer/session.py (fix_spot), sandbox/picture_jail.py.
from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import numpy as np

from meshpipeline.contracts import fix_spot as FX
from meshpipeline.contracts.fix_spot import Way

OP, FILE = "fix_spot", "spot.json"
#: layers: fewer, thinner or none there; finer_cells: smaller cells round the place; fill_with: another filler; script:
#: Opus's own python sets the layer heights there
HOWS = ("layers", "finer_cells", "fill_with", "layer_script")
FILLS = ("hxt", "delaunay", "tetrahedra")
#: places nearer each other than this many wall cells are said as one; at most this many are SHOWN (an even
#: sample, its size said; every one is counted and fixed)
ONE_PLACE_CELLS, MOST_PLACES = 6.0, 8
#: what a layer script may print: rows of x, y, z, reach (mm) and height share
MOST_ROWS = 5000


def of(controls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [c for c in controls or [] if c.get("op") == OP]


def problems(c: dict[str, Any]) -> list[str]:
    """What is wrong with a fix, in words (engineer/controls)."""
    how, out = c.get("how"), []

    def num(k: str) -> float | None:
        v = c.get(k)
        return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None
    if how not in HOWS:
        return ["how: one of " + ", ".join(HOWS)]
    for p in c.get("at_mm") or []:
        if not (isinstance(p, (list, tuple)) and len(p) == 3 and all(isinstance(v, (int, float)) for v in p)):
            out.append("at_mm: places as [x, y, z] in mm")
            break
    if num("reach_mm") is not None and num("reach_mm") <= 0:
        out.append("reach_mm: above 0")
    if c.get("box_mm") is not None and not _is_box(c["box_mm"]):
        out.append("box_mm: its two corners, [[x, y, z], [x, y, z]] in mm")
    if how == "layers":
        n, h = num("count"), num("height")
        if (n is None) == (h is None):
            out.append("count (layers left there, 0 for none) or height (the share of the stack's height, 0 to 1): one")
        elif (n is not None and (n < 0 or n != int(n))) or (h is not None and not 0 <= h <= 1):
            out.append("count: a whole number, 0 or more; height: 0 to 1")
    elif how == "finer_cells" and not (num("size_mm") or 0) > 0:
        out.append("size_mm: above 0")
    elif how == "fill_with" and c.get("fill") not in FILLS:
        out.append("fill: one of " + ", ".join(FILLS))
    elif how == "layer_script" and not str(c.get("code") or "").strip():
        out.append("code: the python to run")
    return out


def read(folder: Path) -> dict[str, Any] | None:
    try:
        return json.loads((Path(folder) / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _json(p: Path) -> dict[str, Any]:
    try:
        got = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return got if isinstance(got, dict) else {}


def _plain(controls: list[dict[str, Any]]) -> list[str]:
    return [json.dumps({k: v for k, v in c.items() if k not in ("id", "note")}, sort_keys=True) for c in controls]


# ------------------------------------------------------------------------------------------------- what Opus is told
def clusters(P: np.ndarray, near: float) -> list[tuple[np.ndarray, float]]:
    """Places taken together: [(middle, how far its places reach from it)], every place in one, the most places first."""
    from scipy.spatial import cKDTree
    P = np.asarray(P, dtype=float).reshape(-1, 3)
    if not len(P):
        return []
    tree, left, out = cKDTree(P), np.ones(len(P), bool), []
    crowd = tree.query_ball_point(P, near, return_length=True)
    for k in np.argsort(-crowd, kind="stable"):
        if left[k]:
            at = np.asarray(tree.query_ball_point(P[k], near), dtype=np.int64)
            mine = P[at[left[at]]]
            left[at] = False
            mid = mine.mean(axis=0)
            out.append((mid, float(np.linalg.norm(mine - mid, axis=1).max()), len(mine)))
    return [(m, r) for m, r, _n in sorted(out, key=lambda x: -x[2])]


def _faces_at(P: np.ndarray, scene_npz: Path) -> list[tuple[str, float]]:
    """The CAD face nearest each place and how far off it is (mm)."""
    from meshpipeline.engineer.cad_gap import nearest
    a = np.load(scene_npz)
    off, tri = nearest(np.asarray(P, dtype=float), np.asarray(a["X"], dtype=float)[a["T"]])
    return [(f"F{int(a['F'][k])}", float(d)) for d, k in zip(off, tri, strict=True)]


def _columns(ws: Path, c: dict[str, Any], scene_npz: Path, cell_mm: float) -> np.ndarray:
    """The wall's nodes (mm) a fix names by its faces or its box: where its layer columns stand. A face's rim is the face's
    too: a node as near to it as to any other, within a twentieth of a wall cell."""
    from meshpipeline.engines.bodyfit import spot_fill as SF
    V, T = SF.wall_nodes(ws)
    V = V[np.unique(T)]
    if c.get("box_mm"):
        lo, hi = np.sort(np.asarray(c["box_mm"], dtype=float), axis=0)
        return V[((V >= lo) & (V <= hi)).all(axis=1)]
    from meshpipeline.engineer.cad_gap import nearest
    a = np.load(scene_npz)
    tris = np.asarray(a["X"], dtype=float)[a["T"]]
    of = np.isin(a["F"], [int(str(f)[1:]) for f in c["faces"] if str(f)[1:].isdigit()])
    if not len(V) or not of.any():
        return V[:0]
    return V[nearest(V, tris[of])[0] <= nearest(V, tris)[0] + cell_mm / 20]


def cured(before: dict[str, Any], P: np.ndarray, near: float) -> dict[str, int]:
    """What the last fix did to the places it was made for: how many of them are still bad (within `near` mm)."""
    from scipy.spatial import cKDTree
    B = np.asarray(before.get("all_mm") or [], dtype=float).reshape(-1, 3)
    if not len(B):
        return {}
    still = int((cKDTree(P).query(B)[0] <= near).sum()) if len(P) else 0
    return {"were": len(B), "still": still, "cured": len(B) - still}


def sample(n: int, most: int) -> list[int]:
    """Which of `n` rows are shown when only `most` are: the first and the rest evenly."""
    return sorted({int(k) for k in np.linspace(0, n - 1, most)}) if n > most else list(range(n))


def say(out: Path, spot: dict[str, Any], scene: Path) -> dict[str, Any]:
    """The spot written beside the build, as Opus reads it: the stage, the faces and parts, the places, the reason, what
    was kept."""
    plan = _json(out / "plan.json")
    wall = float(plan.get("wall_m") or 0.0) * 1e3
    P = np.asarray(spot.get("at_mm") or [], dtype=float).reshape(-1, 3)
    groups = clusters(P, max(ONE_PLACE_CELLS * wall, 1e-9))
    rows: list[dict[str, Any]] = []
    if groups:
        named = _faces_at(np.array([m for m, _r in groups]), scene.with_suffix(".npz"))
        rows = [{"at_mm": [round(float(v), 3) for v in m], "across_mm": round(2 * r, 3), "face": f,
                 "off_the_face_mm": round(d, 3)} for (m, r), (f, d) in zip(groups, named, strict=True)]
    share = np.asarray(spot.get("layer_share") or [], dtype=float)
    if len(share) == len(P):
        for row, (m, r) in zip(rows, groups, strict=True):       # (how high the layers stand there now)
            row["layers_share_now"] = round(float(share[np.linalg.norm(P - m, axis=1) <= r + 1e-6].max(initial=0.0)), 3)
    faces = list(dict.fromkeys(r["face"] for r in rows))
    part_of = {str(f.get("id")): f.get("parts") or [] for f in _json(scene).get("faces") or []}
    spots = len(rows)
    rows = [rows[k] for k in sample(spots, MOST_PLACES)]
    got = {"why": spot.get("why"), "kind": spot.get("kind"), "count": int(spot.get("count") or 0), "faces": faces,
           "parts": sorted({str(p) for f in faces for p in part_of.get(f) or []}), "at_mm": [r["at_mm"] for r in rows],
           "places": rows, "spots": spots,
           **({"places_shown": f"{len(rows)} of {spots} spots, evenly; a fix with no at_mm is made at all of them"}
              if spots > len(rows) else {}), "places_known": bool(rows), "surface_kept": "wall" in (spot.get("kept") or []),
           "kept": spot.get("kept") or [], "wall_cell_mm": round(wall, 4),
           "layers": int(plan.get("layers") or 0), "layers_height_mm": round(_stack_mm(plan), 4),
           "all_mm": P.round(4).tolist(),
           **{k: spot[k] for k in ("checks", "in_the_layers", "in_the_fill", "crossings", "found_by", "suspected", "layers_that_fit", "space",
                                  "openings")
              if spot.get(k)}}
    last = (of(_json(out / "job.json").get("controls") or []) or [{}])[-1]
    before = read(out.parent / str(last.get("base") or "")) if last.get("base") else None
    if before and before.get("kind") == got["kind"] and (did := cured(before, P, wall / 2)):
        got["of_the_places_fixed"] = {"build": str(last["base"]), **did}
    (out / FILE).write_text(json.dumps(got), encoding="utf-8")
    return got


def pictures(out: Path, scene: Any) -> tuple[list[bytes], list[dict[str, Any]]]:
    """The spot on the part, and the surface the stopped step was given, close up (engineer/spot_pictures)."""
    from meshpipeline.engineer import spot_pictures as SP
    from meshpipeline.engines.bodyfit import spot_fill as SF
    spot = read(out) or {}
    if not spot.get("places"):
        return [], []
    case = out / "case" / (f"_spaces/s{spot['space']}" if spot.get("space") else ".")
    surface = None
    if spot.get("kind") == "fill" and (case / SF.FILL_SURFACE).is_file():
        with np.load(case / SF.FILL_SURFACE) as z:
            surface = (z["X"], z["T"], "the surface the fill was given: the layers' top, and the cubes' join")
    elif any((case / f).is_file() for f in WALLS):
        surface = (*SF.wall_nodes(case), "the wall as meshed")
    reach = max(float(spot["places"][0].get("across_mm") or 0.0), ONE_PLACE_CELLS * float(spot["wall_cell_mm"]) / 2)
    return SP.shots(scene, list(spot.get("faces") or []), spot["places"][0]["at_mm"], surface, reach)


def _stack_mm(plan: dict[str, Any]) -> float:
    n, g = int(plan.get("layers") or 0), float(plan.get("layer_growth") or 1.2)
    return sum(float(plan.get("first_m") or 0.0) * 1e3 * g ** k for k in range(n))


def not_run(run_dir: Path, out: Path, controls: list[dict[str, Any]], why: str) -> None:
    """A fix that could not be made: the spot is the one it went on from, still there (kind "fix")."""
    was = read(run_dir / "builds" / str(of(controls)[-1].get("base") or "")) or {} if of(controls) else {}
    (out / FILE).write_text(json.dumps({**{"faces": [], "parts": [], "at_mm": [], "places": []}, **was, "kind": "fix",
                                        "why": why}), encoding="utf-8")


def words(spot: dict[str, Any]) -> str:
    where = {"cubes": "the cubes", "layers": "the wall layers", "fill": "the fill between the layers and the cubes",
             "join": "the join between the cubes and the band", "cells": "the finished cells",
             "memory": "the machine's memory", "quiet": "a step that made no progress"}.get(str(spot.get("kind")), "")
    at = "; ".join(f"{r['face']} near ({', '.join(f'{v:g}' for v in r['at_mm'])}) mm" for r in spot["places"][:4])
    n = int(spot.get("spots") or len(spot["places"]))
    if spot.get("in_the_layers") or spot.get("in_the_fill"):
        where += (f" ({int(spot.get('in_the_layers') or 0):,} of the broken ones in the wall layers, which no other filler changes, "
                  f"{int(spot.get('in_the_fill') or 0):,} in the fill)")
    did = spot.get("of_the_places_fixed") or {}
    if did:
        where += f" (of the {did['were']:,} places the last fix was made at, {did['cured']:,} are cured and {did['still']:,} are still bad)"
    return f"stopped {'at one spot' if n < 2 else 'at ' + str(n) + ' spots'}, {where}: {spot.get('why')}" + (f" - at {at}" if at else " - no place was named")


# ------------------------------------------------------------------------------------------------- the build after a fix
def go_on(run_dir: Path, out: Path, controls: list[dict[str, Any]], job: dict[str, Any]) -> bool:
    """This build's case, taken from the build that stopped, when nothing but its last fix changed since: its wall and
    cubes are kept. False: the case is planned anew."""
    got = of(controls)
    if not got:
        return False
    was = run_dir / "builds" / str(got[-1].get("base") or "")
    if read(was) is None or not any((was / "case" / f).is_file() for f in WALLS) \
            or _plain(_json(was / "job.json").get("controls") or []) != _plain([c for c in controls if c is not got[-1]]):
        return False
    ws = out / "case"
    shutil.rmtree(ws, ignore_errors=True)
    shutil.copytree(was / "case", ws, ignore=shutil.ignore_patterns("log.*", "*.log", "polyMesh.*", "bodyfit_report.json",
                                                                    "mesh_quality.json", "bodyfit_collapse.json"))
    shutil.rmtree(ws / "constant" / "polyMesh", ignore_errors=True)
    if _json(was / "plan.json").get("size_file") and (ws / SIZES_AS_PLANNED).is_file():
        shutil.copy2(ws / SIZES_AS_PLANNED, ws / str(_json(was / "plan.json")["size_file"]))
    shutil.copy2(was / "plan.json", out / "plan.json")
    res = _json(was / "result.json")
    fixes = {c.get("id") for c in of(controls)}
    from meshpipeline.engineer.routes.base import write_json
    write_json(out / "result.json", {
        "ok": False, "planned": True, "engine": "bodyfit", "error": "",
        "applied": [r for r in res.get("applied") or [] if r.get("id") not in fixes],
        "notes": [*(n for n in res.get("notes") or [] if not str(n).startswith("goes on from ")),
                  f"goes on from {was.name}: its wall and cubes are kept, only the spot changes"]})
    return True


def arm(run_dir: Path, out: Path, controls: list[dict[str, Any]], *, resumed: bool, cores: int = 1) -> str:
    """The engineer's fixes written into the case the mesher reads. '' or why a fix could not be."""
    from meshpipeline.engines.bodyfit import plan as P
    from meshpipeline.engines.bodyfit import spot_fill as SF
    ws = out / "case"
    spec = P.read_spec(ws)
    # (the regions of the earlier fixes are in a resumed case already: they are set from the plan each time)
    spec["regions"] = list(_json(out / "plan.json").get("regions") or [])
    rows: list[dict[str, Any]] = []
    for c in of(controls):
        spot = read(run_dir / "builds" / str(c.get("base") or "")) or {}
        at = c.get("at_mm") or spot.get("all_mm") or []
        how, cid, reach = str(c.get("how")), c.get("id"), float(c.get("reach_mm") or 0.0)
        if c.get("faces") or c.get("box_mm"):
            cell = float(spec.get("wall_m") or 0.0) * 1e3
            at = _columns(ws, c, run_dir / "scene" / "scene.npz", cell).tolist()
            if not at:
                return f"{cid}: no layer column stands there, so nothing would change"
            reach = cell / 20                               # (those columns, not the ones round them)
        if how != "fill_with" and how != "layer_script" and not at:
            return f"{cid}: the stop named no place, so give at_mm (the places in mm)"
        if how == "layers":
            share = float(c.get("height") or 0.0)
            rows.append({"id": cid, "how": "layers", "count": int(c.get("count") or 0),
                         "places": [[*map(float, p), reach, share] for p in at]})
        elif how == "finer_cells":
            wall = float(spec.get("wall_m") or 0.0) * 1e3
            r0 = reach or ONE_PLACE_CELLS * wall / 2
            if SF.inside(spec):
                _finer_inside(ws, spec, [(m, r + r0) for m, r in clusters(np.asarray(at, dtype=float), r0)],
                              float(c["size_mm"]))
                rows.append({"id": cid, "how": "finer_cells"})
                continue
            spec["regions"] += [{"sphere": [*(float(v) * 1e-3 for v in m), (r + r0) * 1e-3],
                                 "m": float(c["size_mm"]) * 1e-3, "id": cid}
                                for m, r in clusters(np.asarray(at, dtype=float), r0)]
            rows.append({"id": cid, "how": "finer_cells"})
        elif how == "fill_with":
            rows.append({"id": cid, "how": "fill_with", "fill": str(c["fill"])})
        else:
            got, why = script_rows(str(c.get("code") or ""), ws, spot, cores=cores)
            if why:
                return f"{cid}: {why}"
            if got["HEIGHTS"]:
                rows.append({"id": cid, "how": "layers", "count": 0, "places": got["HEIGHTS"]})
            for size in sorted({r[4] for r in got["SIZES"]}):
                balls = [(np.asarray(r[:3], dtype=float), r[3]) for r in got["SIZES"] if r[4] == size]
                if SF.inside(spec):
                    _finer_inside(ws, spec, balls, size)
                else:
                    spec["regions"] += [{"sphere": [*(float(v) * 1e-3 for v in m), r * 1e-3], "m": size * 1e-3, "id": cid}
                                        for m, r in balls]
            c["sized"] = len(got["SIZES"])          # (said on its row)
    if not spec["regions"]:
        spec.pop("regions")
    spec.update({SF.DRIVEN: True, SF.FIXES: rows, SF.RESUME: resumed})
    P.write_spec(ws, spec)
    return ""


#: the wall a stopped case holds (outside a body, inside a part, several spaces inside one)
WALLS = ("bodyfit_surface.stl", "bodyfit_isurface.msh", "_spaces/s1/bodyfit_isurface.msh")
#: the size file inside a part as the plan wrote it, beside the one with the fixes' points in it
SIZES_AS_PLANNED = "spot_sizes_planned.txt"


def _finer_inside(ws: Path, spec: dict[str, Any], places: list[tuple[np.ndarray, float]], size_mm: float) -> None:
    """Smaller cells round each place (mm) inside a part: points added to the size file the fill reads (the wall is
    kept, so only the fill is made finer)."""
    from meshpipeline.engineer.routes.hexcore_internal import region_points
    from meshpipeline.engines.bodyfit import internal_plan as IP
    f = ws / str(spec["size_file"])
    if not (ws / SIZES_AS_PLANNED).is_file():
        shutil.copy2(f, ws / SIZES_AS_PLANNED)
    P, h = IP.read_sizes(f)
    hold = IP.read_hold(f)
    for m, r in places:
        got = region_points({"sphere": [*map(float, m), float(r)]}, size_mm * 1e-3)
        if got is not None and len(got[0]):
            Q, keep = got
            P, h = np.vstack([P, Q]), np.concatenate([h, np.full(len(Q), size_mm * 1e-3)])
            hold = np.concatenate([hold, np.full(len(Q), keep)])
    IP.write_sizes(f, P, h, hold, cap=False)
    for k in ("h_min_m", "min_m"):
        if spec.get(k):
            spec[k] = min(float(spec[k]), size_mm * 1e-3)


#: the script's names, from the files beside it
_BEFORE = '''import json, numpy as np
_w = np.load({wall!r}); NODES, TRIANGLES = _w["V"], _w["T"]
SPOT = json.loads({spot!r}); LAYERS_MM = SPOT.get("layers_height_mm"); WALL_CELL_MM = SPOT.get("wall_cell_mm")
'''
_AFTER = '''
print("\\nROWS" + json.dumps({k: [[round(float(v), 5) for v in r] for r in globals().get(k, [])] for k in ("HEIGHTS", "SIZES")}))
'''


def script_rows(code: str, ws: Path, spot: dict[str, Any], *, cores: int = 1) -> tuple[dict[str, list[list[float]]], str]:
    """Opus's own layers and cells at the spot: its script runs locked down on the wall's nodes and triangles and leaves
    HEIGHTS, rows of x, y, z, reach (mm) and the share of the stack's height kept there, and / or SIZES, rows of x, y, z,
    reach and the cell size there (mm). (both, why not)."""
    import io

    from meshpipeline.engines.bodyfit import spot_fill as SF
    from meshpipeline.sandbox import picture_jail as JAIL
    if spot.get("space"):
        ws = ws / "_spaces" / f"s{spot['space']}"
    if not any((ws / f).is_file() for f in WALLS):
        return {}, "a script needs the wall of the build that stopped, and this one starts anew"
    V, T = SF.wall_nodes(ws)
    buf = io.BytesIO()
    np.savez(buf, V=V, T=T)
    told = json.dumps({k: v for k, v in spot.items() if k != "all_mm"} | {"at_mm": spot.get("all_mm") or []})
    head = ("import os as _o, sys as _s\n"
            "_d = _o.path.join(_o.path.dirname(_o.getcwd()), 'data')\n")
    run = JAIL.run(head + _BEFORE.format(wall="wall.npz", spot=told).replace("np.load('wall.npz')",
                                                                             "np.load(_o.path.join(_d, 'wall.npz'))")
                   + code + _AFTER, {"wall.npz": buf.getvalue()},
                   limits=JAIL.Limits(printed_chars=400_000), cores=cores)
    # (the jail is the picture jail and says a script that saved no picture failed: ROWS is this script's last line)
    if "ROWS" not in run.printed:
        return {}, f"the script stopped: {run.error or 'it left neither HEIGHTS nor SIZES'}"
    out: dict[str, list[list[float]]] = {}
    for name, last, ok in (("HEIGHTS", "share 0 to 1", lambda v: (v >= 0) & (v <= 1)),
                           ("SIZES", "size_mm above 0", lambda v: v > 0)):
        try:
            rows = np.asarray(json.loads(run.printed.rsplit("ROWS", 1)[1])[name], dtype=float).reshape(-1, 5)
        except ValueError:
            return {}, f"{name}: rows of x, y, z, reach_mm, {last}"
        if len(rows) > MOST_ROWS or not np.isfinite(rows).all() or (rows[:, 3] <= 0).any() or not ok(rows[:, 4]).all():
            return {}, f"{name}: up to {MOST_ROWS} rows of x, y, z, reach_mm above 0, {last}"
        out[name] = rows.tolist()
    return (out, "") if out["HEIGHTS"] or out["SIZES"] else ({}, "the script left neither HEIGHTS nor SIZES")


def fix_rows(controls: list[dict[str, Any]], record: dict[str, Any]) -> list[dict[str, Any]]:
    """Each fix's row for the build: what it did, from the mesher's record."""
    shaped = {r.get("id"): r for r in record.get("layer_shapes") or []}
    kept = " and ".join(record.get("kept") or [])
    out = []
    for c in of(controls):
        how, r = c.get("how"), shaped.get(c.get("id"))
        if c.get("sized") and not r:
            note, done = f"your script set the cell size at {c['sized']} place(s)", True
        elif how in ("layers", "layer_script"):
            low = int((r or {}).get("lower_already") or 0)
            note = ("no column of layers stands there: nothing changed" if not r or not r["columns"] + low else
                    f"all {low} layer columns there were that low already: nothing changed" if not r["columns"] else
                    f"{r['columns']} of {r['of']} layer columns set"
                    + (f", {r['tapered']} beside them tapered" if r["tapered"] else "")
                    + (f", {r['bare_now']} with no layers now" if r["bare_now"] else "") + (f", {low} there were lower already" if low else "")
                    + ("; gmsh's own extrusion cannot leave layers out at a place and does not see its columns run into each other, "
                       "so all the layers were built column by column" if r.get("by_columns") else "; every other column as it was"))
            done = bool(r and r["columns"])
        elif how == "finer_cells":
            note, done = f"cells of {float(c['size_mm']):g} mm round the place; the cubes were cut again", True
        else:
            note, done = f"filled with {c.get('fill')}", True
        out.append({"id": c.get("id"), "op": OP, "done": done, "note": note + (f" ({kept} kept)" if kept else "")})
    return out


# ------------------------------------------------------------------------------------------------- what Opus is offered here
STEPS = {"cubes": "building the cubes", "layers": "the wall layers", "fill": "the fill between the layers and the cubes",
         "join": "joining the cubes to the layers' fill", "cells": "the finished cells", "memory": "the machine's memory",
         "quiet": "a step that made no progress", FX.UNFORESEEN: "after the wall"}


def step(raw: dict[str, Any]) -> str:
    return STEPS.get(str(raw.get("kind")), str(raw.get("kind") or ""))


def ways(raw: dict[str, Any]) -> dict[str, Way]:
    """What can be done at this stop, by contracts/fix_spot's names. The wall is kept, and the cubes unless a size changes."""
    known = bool(raw.get("all_mm") or raw.get("at_mm"))
    at = () if known else ("at_mm",)
    out: dict[str, Way] = {}
    if int(raw.get("layers") or 0) > 0:
        out["layers"] = Way("tapered into the layers round it (a tight corner, a slot, two walls the stacks meet between). Each "
                            "place says layers_share_now: ask lower than that. Where: at_mm, faces, or more.box_mm (two "
                            "corners: every column standing in it)", needs=("count|height", *(("at_mm|faces|box_mm",) if at else ())))
    out["size"] = Way("the cubes are cut again on the kept wall (the fill or the join pinched between layers and cubes)",
                      needs=("size_mm", *at))
    out["again"] = Way("the whole fill. Right when no place was named: the surface was sound and the filler gave up. "
                       "tetrahedra: no cubes at all, tell the user", by=FILLS, needs=("by",))
    out["repair"] = Way()
    out["script"] = Way("NODES and TRIANGLES are the wall (mm), SPOT the stop with every place in SPOT['at_mm'], LAYERS_MM the "
                        "full stack, WALL_CELL_MM, np; leave HEIGHTS, rows of x, y, z, reach_mm, share of the stack's height "
                        "(0 none), and / or SIZES, rows of x, y, z, reach_mm, cell size in mm", needs=("code",))
    return out


#: what each way takes here: anything else is refused by name, never dropped (22 Dec, the live fan: Opus gave a box round every blade root,
#: the box was lost without a word and 319 of 80,877 columns changed)
TAKES = {"layers": ("count", "height", "at_mm", "reach_mm", "faces", "box_mm"), "size": ("size_mm", "at_mm", "reach_mm"),
         "again": ("by",), "script": ("code",), "repair": ()}


def _is_box(b: Any) -> bool:
    return isinstance(b, (list, tuple)) and len(b) == 2 and all(
        isinstance(p, (list, tuple)) and len(p) == 3 and all(isinstance(v, (int, float)) for v in p) for p in b)


def own(a: dict[str, Any], raw: dict[str, Any]) -> dict[str, Any]:
    """Opus's answer as this step's own command."""
    how = str(a["how"])
    more = dict(a.get("more") or {})
    given = {k: v for k, v in {**more, **a}.items() if k not in ("more", "why") and v not in (None, "", [], {})}
    if extra := [k for k in given if k != "how" and k not in TAKES[how]]:
        raise ValueError(f"{', '.join(extra)}: {how} does not use {'it' if len(extra) == 1 else 'them'} at this step and nothing was "
                         f"set; it takes {', '.join(TAKES[how])}")
    if len(where := [k for k in ("at_mm", "faces", "box_mm") if k in given]) > 1:
        raise ValueError(f"{' and '.join(where)}: say where one way")
    if "box_mm" in given and not _is_box(given["box_mm"]):
        raise ValueError("box_mm: its two corners, [[x, y, z], [x, y, z]] in mm")
    if "reach_mm" in given and "at_mm" not in given and where:
        raise ValueError("reach_mm: it goes with at_mm (or with the stop's own places)")
    at = {k: given[k] for k in ("at_mm", "reach_mm", "faces", "box_mm") if k in given}
    if how == "layers":
        return {"op": OP, "how": "layers", **at, **{k: a[k] for k in ("count", "height") if a.get(k) is not None}}
    if how == "size":
        return {"op": OP, "how": "finer_cells", "size_mm": a["size_mm"], **at}
    if how == "again":
        return {"op": OP, "how": "fill_with", "fill": a["by"]}
    return {"op": OP, "how": "layer_script", "code": a["code"]}


__all__ = ["FILE", "FILLS", "HOWS", "OP", "arm", "clusters", "fix_rows", "go_on", "of", "problems", "read", "say", "words"]
