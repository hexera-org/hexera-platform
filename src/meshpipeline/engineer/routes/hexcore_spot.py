# Responsibility: OPUS FIXES A HEX CORE BUILD WHERE IT STOPPED (Areen, 22 Dec): what it is told of the spot, its fixes
#   (the command fix_spot), and the next build going on from the wall and the cubes the stopped one had made.
# Owns: the fixes of the layers, the fill and the join (HOWS), their check, the case a fixed build starts from.
# Boundaries: the engineer's side. The mesher does what is asked (engines/bodyfit/spot_fill); no fix is chosen here.
# Collaborates with: engineer/routes/hexcore.py (the build), engineer/session.py (fix_spot), sandbox/picture_jail.py.
from __future__ import annotations

import json
import shutil
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np

from meshpipeline.contracts import fix_spot as FX
from meshpipeline.contracts import stop_places as PLACES
from meshpipeline.contracts.fix_spot import Way
from meshpipeline.engineer import fix_args as FA
from meshpipeline.engineer import fix_measured as FM
from meshpipeline.engineer.routes import stands as ST
from meshpipeline.engines.bodyfit import wall_spot as WS

OP, FILE = "fix_spot", "spot.json"
#: layers: fewer, thinner or none there; finer_cells: smaller cells round the place; fill_with: another filler; script:
#: Opus's own python sets the layer heights there; columns: gmsh's extruded layers grown again one by one, the whole wall;
#: as_is: the mesh that stopped only for checks it misses, kept as it stands
HOWS = ("layers", "finer_cells", "fill_with", "layer_script", "columns", "as_is")
FILLS = ("hxt", "delaunay", "tetrahedra")
#: the ways to say round what (faces beside them only where the layers are the wall's)
ROUND_THEM = ("at_mm", "reach_mm", "where")
#: places nearer each other than this many wall cells are said as one
ONE_PLACE_CELLS = 6.0
#: what a layer script may print: rows of x, y, z, reach (mm) and height share
MOST_ROWS = 5000


def of(controls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [c for c in controls or [] if c.get("op") == OP]


def problems(c: dict[str, Any]) -> list[str]:
    """What is wrong with a fix, in words (engineer/controls)."""
    how, out = c.get("how"), []

    def num(k: str) -> float | None:
        return FA.number(c.get(k))
    if how not in HOWS:
        return ["how: one of " + ", ".join(HOWS)]
    if how in ("layers", "finer_cells"):
        try:
            FA.area(c)
        except ValueError as exc:
            out.append(str(exc))
    if how == "layers":
        n, h = num("count"), num("height")
        if (n is None) == (h is None):
            out.append("count (layers left there, 0 for none) or height (the share of the stack's height, 0 to 1): one")
        elif (n is not None and (n < 0 or n != int(n))) or (h is not None and not 0 <= h <= 1):
            out.append("count: a whole number, 0 or more; height: 0 to 1")
    elif how == "finer_cells" and not (num("size_mm") or 0) > 0:
        out.append("size_mm: above 0")
    elif how == "fill_with" and (len(fills := {str(c[k]) for k in ("fill", "volume_mesher") if FA.given(c.get(k))}) != 1
                                 or not fills <= set(FILLS)):
        out.append(("fill and volume_mesher are the same thing here and you gave two: " if len(fills) > 1 else "") + "fill: one of "
                   + ", ".join(FILLS))
    elif how == "layer_script" and not str(c.get("code") or "").strip():
        out.append("code: the python to run")
    return out


def fill_of(c: dict[str, Any]) -> str:
    """The filler a fix names (volume_mesher is the same word)."""
    return str(c.get("fill") or c.get("volume_mesher") or "")


def area_of(c: dict[str, Any], spot: dict[str, Any]) -> FA.Area:
    """Where a fix is made: what it names, else every place the build stopped at. Raises ValueError with why not."""
    a = FA.area(c)
    if not a.named():
        at = [[float(v) for v in p] for p in spot.get("all_mm") or spot.get("at_mm") or []]
        if not at:
            raise ValueError("the stop named no place, so say where: at_mm with a reach_mm, where (a box, or a point with a "
                             "radius_mm)" + ("" if c.get("how") == "finer_cells" else ", or faces"))
        if a.radius:
            a.balls = [[*p, a.radius] for p in at]
        else:
            a.at = at
    return a


def layer_row(c: dict[str, Any], a: FA.Area) -> dict[str, Any]:
    """A layers fix as the mesher reads it (spot_fill.aims): every ball, box and face with what is asked there."""
    h = float(c.get("height") or 0.0)
    return {"id": c.get("id"), "how": "layers", "count": int(c.get("count") or 0), "height": h, "faces": list(a.faces),
            "places": [*([*b, h] for b in a.balls), *([*p, 0.0, h] for p in a.at)], "boxes": [[*b, h] for b in a.boxes]}


# ------------------------------------------------------------------------------------------------- before the build
def before(c: dict[str, Any], was: Path, scene_npz: Path) -> tuple[str, dict[str, Any]]:
    """What a fix would reach on the wall the stopped build kept, known before anything is built: (why it cannot be made as
    given or would change nothing, "" when it can; where it reaches and what stands there now)."""
    from meshpipeline.engines.bodyfit import plan as P
    from meshpipeline.engines.bodyfit import spot_fill as SF
    how, spot, case = str(c.get("how")), read(was) or {}, was / "case"
    if how == "fill_with":
        fill = fill_of(c)
        return (f"{fill} is the filler that stopped: it would do the same again", {}) if fill == spot.get("filled_with") else \
            ("", {"fills": "the whole space between the layers and the cubes" if fill != "tetrahedra" else
                  "the whole mesh, not only at the stop: every hexahedron is left out and all the space off the layers becomes "
                  "tetrahedra. The finished mesh is then no hex core mesh, and the user is told", "filled_when_it_stopped": spot.get("filled_with") or "not filled"})
    if how == "columns":
        return ("", {"changes": "the layers of the whole wall, not only at the stop; the build says how many came out lower and by how much"}) \
            if spot.get("grown_by") == "gmsh" else ("the layers were grown column by column already: it would do the same again", {})
    if how == "layer_script":
        return "", {}
    if how == "as_is":
        return "", {"changes": "nothing: the mesh goes on as it stands, " + _missed_words(spot)}
    try:
        a = area_of(c, spot)
        spec = P.read_spec(case)
    except ValueError as exc:
        return str(exc), {}
    except OSError:
        return "", {}
    if not spec.get("wall_m"):          # (no case kept to look at: the build itself says)
        return "", {}
    if how == "finer_cells":
        return _finer_before(c, a, spec, case, scene_npz)
    n = int(spec.get("layers") or 0)
    if int(c.get("count") or 0) > n:
        return f"count {int(c['count'])}: the stack has {n} layers, so no place can keep more", {}
    row = layer_row(c, a)
    least = SF.least_height(case, spec, [*(f for f in SF.fixes(spec, "layers")), row])
    if 0 < row["height"] < least:
        return (f"height {row['height']:g}: the thinnest stack that can be built is {least:g} of the full height - ask that or "
                "more, or 0 for no layers there"), {}
    if off := FA.off_the_wall(a, scene_npz):
        return off, {}
    space = f"_spaces/s{spot['space']}" if spot.get("space") else "."
    cols = SF.read_columns(case / space)
    said: dict[str, Any] = {"reaches": FA.words(a)}
    if a.at:
        said["reach_mm"] = round(SF.reach(spec, []), 4)
    if cols is None:
        return "", {**said, "wall_reached": "unknown: " + (spot.get("layer_share_unknown") or "no layer columns were kept")}
    to, far = SF.aims(scene_npz, spec, row, cols["V"], cols["T"], cols["H"])
    m = FM.columns(None, cols, to)
    m.pop("before")
    said.update({("height_share_there" if k == "height_share_there_now" else k): v for k, v in m.items()})
    if far:
        said["no_node_in_reach"] = far
    if not m["columns_there"]:
        return f"no layer column stands {FA.words(a)}", said
    s, there, count = cols["s"], np.isfinite(to), row["count"]
    held = cols["layers"] if "layers" in cols else np.where(s > 0, n, 0)
    said["would_be_lowered"] = int((there & ((held > count) if count else (s > to + FM.SAME))).sum())
    if SF.grown_whole(spec) and not SF.by_gmsh([*(f for f in SF.fixes(spec, "layers")), row]) and ("D" not in cols or SF.inside(spec)):
        said["the_rest"] = ("gmsh's own extrusion has one count of layers for the whole wall, so every column is built again one by one, "
                            "none higher than it was: the build says how many came out lower")
    if len(at := np.asarray(spot.get("all_mm") or [], dtype=float).reshape(-1, 3)):
        from scipy.spatial import cKDTree
        said.update(FA.left(at, there[cKDTree(cols["V"]).query(at)[1]], SF.reach(spec, []), scene_npz))
    if not said["would_be_lowered"] and count:
        return (f"it would change nothing: the {m['columns_there']:,} columns {FA.words(a)} hold {m['layers_there_now'][2]:g} layers or "
                f"fewer already, and you ask {count}. A layer fix only takes layers away"), said
    if not said["would_be_lowered"]:
        return (f"it would change nothing: the {m['columns_there']:,} columns {FA.words(a)} stand at {m['height_share_there_now'][2]:g} "
                f"of the full height or lower already, and you ask {float(to[there].min()):.3g}. A layer fix only lowers"), said
    return "", said


def _finer_before(c: dict[str, Any], a: FA.Area, spec: dict[str, Any], case: Path, scene_npz: Path) -> tuple[str, dict[str, Any]]:
    from meshpipeline.engines.bodyfit import spot_fill as SF
    size, wall = float(c["size_mm"]), float(spec.get("wall_m") or 0.0) * 1e3
    r0 = ONE_PLACE_CELLS * wall / 2
    balls = [*a.balls, *([*p, r0] for p in a.at)]
    there = _inside_size(case, spec, balls, a.boxes) if SF.inside(spec) else _cell_mm(spec, balls, a.boxes, scene_npz)
    said = {"reaches": FA.words(a), "cells_there_now_mm": f"about {there:.4g} at most" if there else "unknown",
            **({"reach_mm": round(r0, 4)} if a.at else {})}
    if there and size >= there:
        return f"size_mm {size:g}: the cells there are {there:.4g} mm at most already, so it would make none finer", said
    return "", said


def _cell_mm(spec: dict[str, Any], balls: list[list[float]], boxes: list[list[float]], scene_npz: Path) -> float:
    """The largest cell the plan makes in these places (mm): the cubes' size by their distance from the wall."""
    from meshpipeline.engineer.cad_gap import nearest
    from meshpipeline.engines.bodyfit import hexcore as HX
    core = HX.plan_core(spec)
    with np.load(scene_npz) as z:
        tri = np.asarray(z["X"], float)[z["T"]]
    P = [b[:3] for b in balls] + [[b[i + 3 * k] for i, k in enumerate(w)] for b in boxes for w in np.ndindex(2, 2, 2)]
    more = [b[3] for b in balls] + [0.0] * (8 * len(boxes))
    far = float((nearest(np.asarray(P, float), tri)[0] + more).max()) * 1e-3
    level = next((k for r, k in core["distance_levels"] if far <= r), 0)
    return float(core["cube_max_m"]) / 2 ** level * 1e3


def _inside_size(case: Path, spec: dict[str, Any], balls: list[list[float]], boxes: list[list[float]]) -> float:
    """The largest size the plan's own points ask in these places, inside a part (mm)."""
    from meshpipeline.engines.bodyfit import internal_plan as IP
    from meshpipeline.engines.snappy.stages import inside
    try:
        P, h = IP.read_sizes(case / str(spec["size_file"]))
    except (OSError, ValueError, KeyError):
        return 0.0
    on = inside(np.asarray(P) * 1e3, {"spheres": balls, "boxes": boxes}, None)
    return float(np.asarray(h)[on].max()) * 1e3 if on.any() else 0.0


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
def _faces_at(P: np.ndarray, scene_npz: Path) -> list[tuple[str, float]]:
    """The CAD face nearest each place and how far off it is (mm)."""
    from meshpipeline.engineer.cad_gap import nearest
    a = np.load(scene_npz)
    off, tri = nearest(np.asarray(P, dtype=float), np.asarray(a["X"], dtype=float)[a["T"]])
    return [(f"F{int(a['F'][k])}", float(d)) for d, k in zip(off, tri, strict=True)]


def cured(before: dict[str, Any], P: np.ndarray, near: float, every: bool) -> dict[str, int]:
    """What the last fix did to the places it was made for: how many of them are bad again (within `near` mm). The others are
    cured when this stop named every fault there is, and only not named when the step ended at the first one it met."""
    from scipy.spatial import cKDTree
    B = np.asarray(before.get("all_mm") or [], dtype=float).reshape(-1, 3)
    if not len(B):
        return {}
    still = int((cKDTree(P).query(B)[0] <= near).sum()) if len(P) else 0
    return {"were": len(B), "still": still, "cured" if every else "not_named_this_time": len(B) - still}


#: a stop of a step that did not look any further (engines/bodyfit/spot_fill._stop: every)
FIRST_MET = "what this step named when it stopped: it stops at the first fault it meets, so there may be more"


def misses_there(rows: list[list[Any]]) -> dict[str, dict[str, Any]]:
    """What the cells and faces of one spot miss: by checkMesh's own name for the set, how many and the worst of them."""
    from meshpipeline.engines.bodyfit.bad_cells import FIGURE, LOW_IS_BAD
    out: dict[str, dict[str, Any]] = {}
    for name in dict.fromkeys(r[0] for r in rows):
        values = [float(r[1]) for r in rows if r[0] == name and r[1] is not None]
        what = FIGURE.get(name)
        out[name] = {"how_many": sum(r[0] == name for r in rows),
                     **({f"worst_{what}": (min if what in LOW_IS_BAD else max)(values)} if what and values else {})}
    return out


def _missed_words(spot: dict[str, Any]) -> str:
    """What a mesh kept as it stands misses, for the user."""
    return "with " + (", ".join(f"{int(v):,} in {k}" for k, v in (spot.get("checks") or {}).items()) or "the check it misses") \
        + f" at {len(spot.get('places') or [])} spot(s)"


def say(out: Path, spot: dict[str, Any], scene: Path) -> dict[str, Any]:
    """The spot written beside the build, as Opus reads it: the stage, the faces and parts, the places, the reason, what
    was kept."""
    plan = _json(out / "plan.json")
    wall = float(plan.get("wall_m") or 0.0) * 1e3
    P = np.asarray(spot.get("at_mm") or [], dtype=float).reshape(-1, 3)
    groups = PLACES.rows(P, max(ONE_PLACE_CELLS * wall, 1e-9))
    rows = [row for row, _on in groups]
    faces: list[str] = []
    if rows:
        named = _faces_at(P, scene.with_suffix(".npz"))
        for row, on in groups:                  # (every bad cell on its own nearest face, the one with most of them first)
            on_ = Counter(named[i][0] for i in on)
            row["face"] = on_.most_common(1)[0][0]
            row["off_the_face_mm"] = round(max(named[i][1] for i in on), 3)
            if len(on_) > 1:
                row["faces"] = [f for f, _n in on_.most_common()]
            faces += [f for f in on_ if f not in faces]
    share = np.asarray(spot.get("layer_share") or [], dtype=float)
    if len(share) == len(P):
        for row, on in groups:                  # (how high the layers stand there now)
            row["layers_share_now"] = round(float(share[on].max(initial=0.0)), 3)
    elif spot.get("layer_share_unknown"):
        for row in rows:
            row["layers_share_now"] = "unknown: " + str(spot["layer_share_unknown"])
    misses = list(spot.get("misses") or [])
    if len(misses) == len(P):
        for row, on in groups:
            row["misses"] = misses_there([misses[k] for k in on])
    skin = list(spot.get("skin_faults") or [])
    if len(skin) == len(P):                                       # (what is wrong with the skin there, how many, and what it lies on)
        for row, on in groups:
            here = Counter((str(what), str(where)) for what, where in (skin[k] for k in on))
            row["measured"] = [{"what": what, "how_many": n, **({"on": where} if where else {})} for (what, where), n in here.items()]
    _room(rows, out / "case" / (f"_spaces/s{spot['space']}" if spot.get("space") else "."))
    part_of = {str(f.get("id")): f.get("parts") or [] for f in _json(scene).get("faces") or []}
    gaps = list(spot.get("gaps_mm") or [])
    if len(gaps) == len(P):
        for row, on in groups:                                    # (the narrowest there, for the cells there)
            row["gap_mm"], row["fill_cell_there_mm"] = min((gaps[k] for k in on), key=lambda g: g[0] / g[1])
    guess = bool(spot.get("suspected"))                           # (gaps with no room for a cell, not places where anything was found)
    if guess:
        rows = [{("nearest_face" if k == "face" else k): v for k, v in r.items()} for r in rows]
    got = {"why": spot.get("why"), "kind": spot.get("kind"), "count": int(spot.get("count") or 0), "faces": faces,
           "parts": sorted({str(p) for f in faces for p in part_of.get(f) or []}), "at_mm": [r["at_mm"] for r in rows],
           "places": rows, "places_known": bool(rows) and not guess, "surface_kept": "wall" in (spot.get("kept") or []),
           "wall_kept": (out / "case" / WS.KEPT).is_file(),
           "kept": spot.get("kept") or [], "wall_cell_mm": round(wall, 4),
           "layers": int(plan.get("layers") or 0), "layers_height_mm": round(_stack_mm(plan), 4),
           "all_mm": P.round(4).tolist(), **({"skin_faults": dict(Counter(str(w) for w, _on in skin))} if skin else {}),
           **({"all_misses": misses} if misses else {}),
           **({"places_are": FIRST_MET} if len(P) and not guess and not spot.get("every_fault") else {}),
           **{k: spot[k] for k in ("filled_with", "layer_share_unknown", "grown_by", "checks", "in_the_layers", "in_the_fill", "crossings", "found_by", "suspected", "layers_that_fit", "space",
                                  "openings", "mesh_stands", "bad_cells_why", "every_column_again")
              if spot.get(k)}}
    last = (of(_json(out / "job.json").get("controls") or []) or [{}])[-1]
    before = read(out.parent / str(last.get("base") or "")) if last.get("base") else None
    if before and before.get("kind") == got["kind"] and (did := cured(
            before, P, wall / 2, bool(spot.get("every_fault")) and before.get("found_by") == got.get("found_by"))):
        got["of_the_places_fixed"] = {"build": str(last["base"]), **did}
    (out / FILE).write_text(json.dumps(got), encoding="utf-8")
    return got


#: how far off its own node a look across starts, of the wall's cell there
OFF_THE_WALL = 1e-3


def _room(rows: list[dict[str, Any]], case: Path) -> None:
    """How far the wall across is at each place, along the way the layers grow there (mm), and the wall's own cell
    there: what a layer height or a size is chosen from."""
    from meshpipeline.engines.bodyfit import spot_fill as SF
    cols = SF.read_columns(case) if rows else None
    if cols is None:
        for r in rows:
            r["room_mm"] = "unknown: no layer columns were kept"
        return
    from scipy.spatial import cKDTree

    from meshpipeline.cad.nearest_triangle import ahead
    V, T = cols["V"], cols["T"]
    n = np.cross(V[T[:, 1]] - V[T[:, 0]], V[T[:, 2]] - V[T[:, 0]])
    order = np.argsort(T.ravel(), kind="stable")
    first = np.searchsorted(T.ravel()[order], np.arange(len(V) + 1))
    at = cKDTree(V).query(np.asarray([r["at_mm"] for r in rows], float))[1]
    way, cell = np.zeros((len(rows), 3)), np.zeros(len(rows))
    for i, k in enumerate(at):
        mine = order[first[k]:first[k + 1]] // 3
        w = n[mine].sum(axis=0)
        way[i] = w / (np.linalg.norm(w) or 1.0)
        cell[i] = np.linalg.norm(V[T[mine]] - np.roll(V[T[mine]], 1, axis=1), axis=2).mean()
    # (from a little off the wall, so that its own triangles are not what is met)
    off = OFF_THE_WALL * cell
    far = off + ahead(V[at] + off[:, None] * way, way, V[T], float(np.linalg.norm(np.ptp(V, axis=0))))
    for r, h, d in zip(rows, cell, far, strict=True):
        r["wall_cell_there_mm"] = round(float(h), 4)
        r["room_mm"] = round(float(d), 4) if np.isfinite(d) else "open: no wall across from it"


def surface(out: Path, spot: dict[str, Any]) -> tuple[np.ndarray, np.ndarray, str] | None:
    """What the stopped step had to work on (engineer/spot_pictures.surface_of)."""
    from meshpipeline.engines.bodyfit import spot_fill as SF
    case = out / "case" / (f"_spaces/s{spot['space']}" if spot.get("space") else ".")
    if spot.get("kind") == "fill" and (case / SF.FILL_SURFACE).is_file():
        with np.load(case / SF.FILL_SURFACE) as z:
            return z["X"], z["T"], "the surface the fill was given: the layers' top, and the cubes' join"
    return wall(out, spot)


def wall(out: Path, spot: dict[str, Any]) -> tuple[np.ndarray, np.ndarray, str] | None:
    """The wall this build had meshed (engineer/spot_pictures.wall_of)."""
    from meshpipeline.engines.bodyfit import spot_fill as SF
    case = out / "case" / (f"_spaces/s{spot['space']}" if spot.get("space") else ".")
    return (*SF.wall_nodes(case), "the wall as meshed") if any((case / f).is_file() for f in WALLS) else None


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
             "openings_off": "an opening of the finished mesh", "spaces": "putting the separate spaces side by side",
             "to_openfoam": "writing the finished cells as OpenFOAM's mesh",
             "memory": "the machine's memory", "quiet": "a step that made no progress"}.get(str(spot.get("kind")), "")
    if spot.get("kind") in ("fill", "quiet") and spot.get("filled_with"):
        where += f" (the filler was {spot['filled_with']})"
    n, guess = len(spot["places"]), bool(spot.get("suspected"))   # (a guess is never told as a place on a face)
    at = PLACES.words([("" if guess else f"{r['face']} near ") + f"({', '.join(f'{v:g}' for v in r['at_mm'])}) mm"
                       + (f" ({r['gap_mm']:g} mm wide, a cell there {r['fill_cell_there_mm']:g} mm)" if r.get("gap_mm") else "")
                       + "".join(f" ({m['how_many']} x {m['what']}{', on ' + m['on'] if m.get('on') else ''})" for m in r.get("measured") or [])
                       for r in spot["places"]])
    if spot.get("in_the_layers") or spot.get("in_the_fill"):
        where += (f" ({int(spot.get('in_the_layers') or 0):,} of them in the wall layers, "
                  f"{int(spot.get('in_the_fill') or 0):,} in the fill)")
    did = spot.get("of_the_places_fixed") or {}
    if did:
        where += f" (of the {did['were']:,} places the last fix was made at, {did['still']:,} are still bad and " + (
            f"{did['cured']:,} are cured)" if "cured" in did else
            f"{did['not_named_this_time']:,} are not named this time; this step stops at the first fault it meets)")
    if guess:
        return (f"stopped in {where}: {spot.get('why')} - no place is known: the filler named none and nothing is wrong with the "
                f"skin it was given. Measured in it, the space is narrower than one cell there at {at}")
    if not n:
        return f"stopped at {where}: {spot.get('why')} - where in it is not known"
    return f"stopped {'at one spot' if n < 2 else 'at ' + str(n) + ' spots'}, {where}: {spot.get('why')} - at {at}"


# ------------------------------------------------------------------------------------------------- the build after a fix
def _new(got: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The fixes made on the build that stopped last: the ones this build carries out."""
    return [c for c in got if c.get("base") == got[-1].get("base")]


def go_on(run_dir: Path, out: Path, controls: list[dict[str, Any]], job: dict[str, Any]) -> bool:
    """This build's case, taken from the build that stopped, when nothing but its last fix changed since: its wall and
    cubes are kept. False: the case is planned anew."""
    got = of(controls)
    if not got:
        return False
    was = run_dir / "builds" / str(got[-1].get("base") or "")
    if read(was) is None or not any((was / "case" / f).is_file() for f in WALLS) \
            or _plain(_json(was / "job.json").get("controls") or []) != _plain([c for c in controls if c not in _new(got)]):
        return False
    ws = out / "case"
    shutil.rmtree(ws, ignore_errors=True)
    stands = got[-1].get("how") == "as_is"                      # (the mesh goes on too, with the log of its check)
    shutil.copytree(was / "case", ws, ignore=shutil.ignore_patterns(*(() if stands else ("log.*", "*.log")), "polyMesh.*", "bodyfit_report.json",
                                                                    "mesh_quality.json", "bodyfit_collapse.json"))
    if not stands:
        shutil.rmtree(ws / "constant" / "polyMesh", ignore_errors=True)
    shutil.copy2(was / "plan.json", out / "plan.json")
    res = _json(was / "result.json")
    res.update(res.get(ST.AS_MADE) or {})                       # (a finished mesh that goes on is measured again)
    fixes = {c.get("id") for c in of(controls)}
    from meshpipeline.engineer.routes.base import write_json
    write_json(out / "result.json", {
        "ok": False, "planned": True, "engine": "bodyfit", "error": "",
        "applied": [r for r in res.get("applied") or [] if r.get("id") not in fixes],
        "notes": [*(n for n in res.get("notes") or [] if not str(n).startswith("goes on from ")),
                  f"goes on from {was.name}: " + ("its mesh is kept as it stands" if stands else "its wall and cubes are kept, only the spot changes")]})
    return True


def _finer(spec: dict[str, Any], rows: list[dict[str, Any]], cid: str, balls: list[list[float]], boxes: list[list[float]],
           size: float) -> None:
    """Cells of this size (mm) in these balls and boxes, asked of the cubes or of the size law inside a part."""
    spec["regions"] += [{**({"sphere": [v * 1e-3 for v in b]} if len(b) == 4 else {"box": [v * 1e-3 for v in b]}),
                         "m": size * 1e-3, "id": cid} for b in [*balls, *boxes]]
    rows.append({"id": cid, "how": "finer_cells", "balls": balls, "boxes": boxes})


def arm(run_dir: Path, out: Path, controls: list[dict[str, Any]], *, resumed: bool, cores: int = 1) -> str:
    """The engineer's fixes written into the case the mesher reads. '' or why a fix could not be."""
    from meshpipeline.engines.bodyfit import plan as P
    from meshpipeline.engines.bodyfit import spot_fill as SF
    ws = out / "case"
    spec = P.read_spec(ws)
    # (the regions of the earlier fixes are in a resumed case already: they are set from the plan each time)
    spec["regions"] = list(_json(out / "plan.json").get("regions") or [])
    rows: list[dict[str, Any]] = []
    scene_npz = run_dir / "scene" / "scene.npz"
    for c in of(controls):
        spot = read(run_dir / "builds" / str(c.get("base") or "")) or {}
        how, cid = str(c.get("how")), str(c.get("id"))
        if how in ("fill_with", "columns", "as_is"):
            rows.append({"id": cid, "how": how, **({"fill": fill_of(c)} if how == "fill_with" else {})})
            continue
        if how == "layer_script":
            got, why = script_rows(str(c.get("code") or ""), ws, spot, cores=cores,
                                   least=SF.least_height(ws, spec, SF.fixes(spec, "layers")))
            if why:
                return f"{cid}: {why}"
            if got["HEIGHTS"]:
                rows.append({"id": cid, "how": "layers", "count": 0, "places": got["HEIGHTS"]})
            for size in sorted({r[4] for r in got["SIZES"]}):
                _finer(spec, rows, cid, [r[:4] for r in got["SIZES"] if r[4] == size], [], size)
            c["sized"] = len(got["SIZES"])          # (said on its row)
            continue
        try:
            a = area_of(c, spot)
        except ValueError as exc:
            return f"{cid}: {exc}"
        if how == "layers":
            rows.append(layer_row(c, a))
            continue
        r0, size = ONE_PLACE_CELLS * float(spec.get("wall_m") or 0.0) * 1e3 / 2, float(c["size_mm"])
        # (places with no reach of their own: the ones close together in one ball round them all)
        balls = [*a.balls, *([*r["at_mm"], r.get("across_mm", 0.0) + r0] for r, _on in PLACES.rows(a.at, r0))]
        _finer(spec, rows, cid, balls, a.boxes, size)
    if any(r.get("faces") for r in rows):
        with np.load(scene_npz) as z:
            for at in (ws, *(d for d in ws.glob("_spaces/s*") if d.is_dir())):       # (each space inside has its own columns)
                np.savez(at / SF.FACES, X=z["X"], T=z["T"], F=z["F"])
    if spec["regions"] and SF.inside(spec):
        # (the size law inside a part goes no finer than the plan's smallest cell)
        for k in ("h_min_m", "min_m"):
            if spec.get(k):
                spec[k] = min([float(spec[k]), *(float(r["m"]) for r in spec["regions"])])
    if not spec["regions"]:
        spec.pop("regions")
    spec.update({SF.FIXES: rows, SF.RESUME: resumed})
    P.write_spec(ws, spec)
    return ""


#: the wall a stopped case holds (outside a body, inside a part, several spaces inside one)
WALLS = ("bodyfit_surface.stl", "bodyfit_isurface.msh", "_spaces/s1/bodyfit_isurface.msh")


#: the script's names, from the files beside it
_BEFORE = '''import json, numpy as np
_w = np.load({wall!r}); NODES, TRIANGLES = _w["V"], _w["T"]
SPOT = json.loads({spot!r}); LAYERS_MM = SPOT.get("layers_height_mm"); WALL_CELL_MM = SPOT.get("wall_cell_mm")
'''
_AFTER = '''
print("\\nROWS" + json.dumps({k: [[round(float(v), 5) for v in r] for r in globals().get(k, [])] for k in ("HEIGHTS", "SIZES")}))
'''


def script_rows(code: str, ws: Path, spot: dict[str, Any], *, cores: int = 1, least: float = 0.0) -> tuple[dict[str, list[list[float]]], str]:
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
    told = json.dumps({k: v for k, v in spot.items() if k not in ("all_mm", "all_misses")}
                      | {"at_mm": spot.get("all_mm") or [], "misses": spot.get("all_misses") or []})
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
        if name == "HEIGHTS" and (thin := int(((rows[:, 4] > 0) & (rows[:, 4] < least)).sum())):
            return {}, (f"HEIGHTS: {thin} row(s) ask a share under {least:g}, the thinnest stack that can be built: ask that or "
                        "more, or 0 for no layers there")
        out[name] = rows.tolist()
    return (out, "") if out["HEIGHTS"] or out["SIZES"] else ({}, "the script left neither HEIGHTS nor SIZES")


def fix_rows(controls: list[dict[str, Any]], record: dict[str, Any], *, out: Path | None = None) -> list[dict[str, Any]]:
    """Each fix's row for the build: what it did, from the mesher's record and measured against the build it went on from."""
    shaped = {r.get("id"): r for r in record.get("layer_shapes") or []}
    kept = " and ".join(record.get("kept") or [])
    rows, new = [], [c.get("id") for c in _new(got)] if (got := of(controls)) else []
    for c in got:
        how, r = c.get("how"), shaped.get(c.get("id"))
        m = measured(out, c) if out is not None and c.get("id") in new and how != "as_is" else {}
        if c.get("sized") and not r:
            note, done = f"your script set the cell size at {c['sized']} place(s)" + ("; " + FM.cells_words(m, "cubes") if m else ""), True
        elif how in ("layers", "layer_script"):
            low = int((r or {}).get("lower_already") or 0)
            note = ("no column of layers stands there: nothing changed" if r and not r["columns"] + low else
                    "the build stopped before its layers were grown: it changed nothing yet" if not r else
                    f"all {low} layer columns there were that low already: nothing changed" if not r["columns"] else
                    f"{r['columns']} of {r['of']} layer columns set"
                    + (f", {r['tapered']} beside them tapered" if r["tapered"] else "")
                    + (f", {r['bare_now']} with no layers now" if r["bare_now"] else "") + (f", {low} there were lower already" if low else "")
                    + ("; gmsh's own extrusion cannot leave layers out at a place and does not see its columns run into each "
                       "other, so all the layers were built column by column" if r.get("by_columns") else ""))
            for far in (r or {}).get("nearest_taken") or []:
                note += f"; no wall node is in reach of {tuple(far['at_mm'])}: the nearest, {far['nearest_node_mm']:g} mm off, was taken"
            if m:
                note += "; " + FM.columns_words(m)
            done = bool(r and r["columns"])
        elif how == "as_is":
            done = "mesh" in (record.get("kept") or [])
            was = (read(out.parent / str(c.get("base") or "-")) if out is not None else None) or {}
            note = "the mesh kept as it stood, " + _missed_words(was) if done else "no mesh stood to be kept: this one was made anew"
        elif how == "columns":
            done = not isinstance(m.get("layers"), str)
            note = "every layer column of the wall was grown again one by one; " + FM.columns_words(m) if m else "every layer column of the wall is grown one by one"
        elif how == "finer_cells":
            note, done = f"cells of {float(c['size_mm']):g} mm asked there" + ("; " + FM.cells_words(m, "cubes") if m else ""), True
            if m and not isinstance(m.get("cells"), str):
                note += ". Between the layers and the cubes the same size is asked of the filler"
        else:
            ran, asked = str(record.get("filler_ran") or ""), fill_of(c)
            done = ran == asked or (asked == "tetrahedra" and bool(ran))
            note = (f"filled with {asked}" + (f", by {ran}: the whole mesh, no hexahedron is left in it" if asked == "tetrahedra" else "") if done else
                    "the build stopped before the fill: it changed nothing yet" if not ran else
                    f"{asked} was asked and {ran} ran: this wall's layers end in steps only {ran} fills")
            m = {"filler_asked": asked, "filler_ran": ran or "none yet"}
        rows.append({"id": c.get("id"), "op": OP, "done": done, "note": note + (f" ({kept} kept)" if kept else ""),
                     **({"measured": m} if m else {})})
    return rows


def measured(out: Path, c: dict[str, Any]) -> dict[str, Any]:
    """What a fix changed, read from this build's case beside the one it went on from (fix_measured), stopped or not."""
    from meshpipeline.engines.bodyfit import hexcore as HX
    from meshpipeline.engines.bodyfit import plan as P
    from meshpipeline.engines.bodyfit import spot_fill as SF
    was, case = out.parent / str(c.get("base") or "-"), out / "case"
    try:
        spec = P.read_spec(case)
        mine = [r for r in spec.get(SF.FIXES) or [] if r.get("id") == c.get("id")]
        row = next((r for r in mine if r["how"] in ("layers", "columns")), None)
        if row is None:
            area = {"spheres": [[v * 1e-3 for v in b] for r in mine for b in r.get("balls") or []],
                    "boxes": [[v * 1e-3 for v in b] for r in mine for b in r.get("boxes") or []]}
            core = f"{HX.CORE_DIR}/core"
            return FM.cells(was / "case" / core, case / core, area) if (case / core).is_dir() else {}
        space = f"_spaces/s{s}" if (s := (read(was) or {}).get("space")) else "."
        now = SF.read_columns(case / space)
        return FM.columns(SF.read_columns(was / "case" / space), now, None if now is None else np.zeros(len(now["V"])) if row["how"] == "columns" else
                          SF.aims(case / SF.FACES, spec, row, now["V"], now["T"], now["H"])[0])
    except (OSError, ValueError, KeyError) as exc:
        return {"layers": f"unknown: it could not be read ({type(exc).__name__}: {str(exc)[:120]})"} \
            if c.get("how") != "finer_cells" else {"cells": f"unknown: it could not be read ({type(exc).__name__}: {str(exc)[:120]})"}


def on_mesh(out: Path, controls: list[dict[str, Any]], applied: list[dict[str, Any]], walls: list[str]) -> None:
    """The finished mesh where each new fix was made, on its row: the layers and the cells there beside the rest."""
    from meshpipeline.engines.bodyfit import plan as P
    from meshpipeline.engines.bodyfit import spot_fill as SF
    got, case = of(controls), out / "case"
    if not got:
        return
    spec = P.read_spec(case)
    rows: dict[str, dict[str, Any]] = {}
    for r in spec.get(SF.FIXES) or []:              # (a script may leave more than one row)
        one = rows.setdefault(str(r.get("id")), {})
        for k in ("places", "boxes", "faces", "balls"):
            one[k] = [*(one.get(k) or []), *(r.get(k) or [])]
    for c in _new(got):
        r, row = rows.get(str(c.get("id"))) or {}, next((x for x in applied if x.get("id") == c.get("id")), None)
        if row is None or not any(r.get(k) for k in ("places", "boxes", "faces", "balls")):
            continue
        area = {"spheres": [[v * 1e-3 for v in b] for b in r.get("balls") or []]
                + [[*(v * 1e-3 for v in x[:3]), SF.reach(spec, x) * 1e-3] for x in r.get("places") or []],
                "boxes": [[v * 1e-3 for v in b[:6]] for b in r.get("boxes") or []], "faces": [int(f[1:]) for f in r.get("faces") or []]}
        tri = None
        if area["faces"]:
            with np.load(case / SF.FACES) as z:
                tri = {"X": (z["X"] * 1e-3)[z["T"]], "F": z["F"]}
        m = FM.on_mesh(case, walls, int(spec.get("layers") or 0), area, tri)
        row["measured"] = {**(row.get("measured") or {}), "on_the_mesh": m}
        row["note"] = f"{row['note']}. On the finished mesh, {FM.on_mesh_words(m)}"


# ------------------------------------------------------------------------------------------------- what Opus is offered here
STEPS = {"cubes": "building the cubes", "layers": "the wall layers", "fill": "the fill between the layers and the cubes",
         "join": "joining the cubes to the layers' fill", "cells": "the finished cells", "memory": "the machine's memory",
         "openings_off": "an opening of the finished mesh", "spaces": "putting the separate spaces side by side",
         "to_openfoam": "writing the finished cells as OpenFOAM's mesh",
         "quiet": "a step that made no progress", FX.UNFORESEEN: "after the wall"}


def step(raw: dict[str, Any]) -> str:
    return STEPS.get(str(raw.get("kind")), str(raw.get("kind") or ""))


def ways(raw: dict[str, Any]) -> dict[str, Way]:
    """Everything that can be done after the wall, by contracts/fix_spot's names, at every stop; what cannot run at this one
    with the fact why. The wall is kept, and the cubes unless a size changes."""
    known = bool(raw.get("all_mm") or raw.get("at_mm")) and not raw.get("suspected")      # (never a guess taken for the place)
    at = () if known else ("at_mm|where",)
    layers = int(raw.get("layers") or 0) > 0
    from meshpipeline.engines.bodyfit.bad_cells import BROKEN
    broken = [k for k in raw.get("checks") or {} if k in BROKEN]
    whole = raw.get("grown_by") == "gmsh"
    return {
        "as_is": Way("the mesh kept with these cells in it, and the user told how many, where and how bad: every cell is whole, so a "
                     "solver runs on it, less exact there. It is then a build like any other, and rework_region changes its cells at a "
                     "place, all the others as they are",
                     cannot="" if raw.get("mesh_stands") else "this build left no finished mesh" if raw.get("kind") != "cells" else
                     f"it has cells no solver runs on ({', '.join(broken)})" if broken else "what is wrong in this mesh is not known"),
        "layers": Way("tapered into the layers round it. Each "
                      "place says layers_share_now: what is asked there is lower than that. Only there and in the ring that steps down to it: every "
                      "other column stays where it stands, also one that is broken"
                      + (". ON THIS BUILD every column and the whole fill are made again another way, none of them higher than it "
                         "was: the builder that grew them has one count for the whole wall" if raw.get("every_column_again") else ""), needs=(
                          "count|height", *(() if known else ("at_mm|where|faces",))), takes=(*ROUND_THEM, "faces"),
                      cannot="" if layers else "this build has no layers: set_layers gives it some"),
        "size": Way("the cubes are cut again on the kept wall, and the space between them and the layers filled again",
                    needs=("size_mm", *at), takes=ROUND_THEM),
        "again": Way("the whole space between the layers and the cubes, filled by another filler. tetrahedra: that has no "
                     "place. Every hexahedron of the mesh is left out, all the space off the layers becomes tetrahedra, and the user is told that "
                     "it is no hex core mesh" + (f". This build's filler was {raw['filled_with']}" if raw.get("filled_with") else "") + (
                         ". columns: not the fill but the layers, which gmsh extruded all at once: every column of the wall grown "
                         "again one by one, each held short of what is across from it and beside it, so their heights change "
                         "everywhere" if whole else
                         ". (columns, the layers grown again one by one, is how they were grown here already)" if layers else ""),
                     by=(*FILLS, *(("columns",) if whole else ())), needs=("by",)),
        "script": Way("NODES and TRIANGLES are the wall (mm), SPOT the stop with every place in SPOT['at_mm'] (and, for a "
                      "finished mesh, what each one misses and its value in SPOT['misses']), LAYERS_MM the "
                      "full stack, WALL_CELL_MM, np; leave HEIGHTS, rows of x, y, z, reach_mm, share of the stack's height "
                      "(0 none), and / or SIZES, rows of x, y, z, reach_mm, cell size in mm", needs=("code",)),
        "repair": Way()}


def earlier(raw: dict[str, Any]) -> dict[str, tuple[Any, dict[str, Any]]]:
    """The steps before the one that failed (contracts/fix_spot.steps_before): the wall, which stood and can be made otherwise."""
    from meshpipeline.engineer import cfd_wall as CW
    wall = {**raw, "kind": "made", "stage": CW.STAGE, "surface_kept": bool(raw.get("wall_kept"))}
    return {CW.step(wall): (CW, wall)}


def own(a: dict[str, Any], raw: dict[str, Any]) -> dict[str, Any]:
    """Opus's answer as this step's own command."""
    how = str(a["how"])
    if how == "as_is":
        return {"op": OP, "how": "as_is"}
    if how == "again":
        return {"op": OP, "how": "columns"} if a["by"] == "columns" else {"op": OP, "how": "fill_with", "fill": a["by"]}
    if how == "script":
        return {"op": OP, "how": "layer_script", "code": a["code"]}
    return {"op": OP, "how": "layers" if how == "layers" else "finer_cells",
            **{k: a[k] for k in (*ROUND_THEM, "faces", "size_mm", "count", "height") if a.get(k) is not None}}


__all__ = ["FILE", "FILLS", "HOWS", "OP", "area_of", "arm", "before", "earlier", "fix_rows", "go_on", "measured", "of", "on_mesh",
           "own", "problems", "read", "say", "step", "ways", "words"]
