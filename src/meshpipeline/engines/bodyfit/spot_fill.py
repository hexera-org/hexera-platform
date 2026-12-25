# Responsibility: HEX CORE'S LAYERS, FILL AND JOIN STOP WHERE THEY FAIL (Areen, 22 Dec: when a step fails the build stops
#   there, keeps the good work, and Opus fixes only that spot). With spec["spots"] the plan's one way of building is run
#   once: no other route, no layers lowered or left out, no plain tetrahedra in its place. A stage that cannot finish is
#   said with its place and its reason (record["spot"]); the wall and the cubes it had made are kept for the next build.
# Owns: the run when the engineer drives (run), what is kept between two builds (KEPT), the local shapes of the layers.
# Boundaries: it chooses no fix; each fix in spec["spot_fixes"] is the engineer's (engineer/routes/hexcore_spot).
# Collaborates with: runner.py (the routes), bodyfit_mesh.py (layered_wall, volume), hexcore_block.py (core and join),
#   prism_layers.py (the columns), bad_cells.py (checkMesh's places).
from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import re
import shutil
import signal
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from meshpipeline.contracts import fix_spot as FX
from meshpipeline.contracts import stop_places as PLACES
from meshpipeline.engines.bodyfit import hexcore as HX
from meshpipeline.engines.bodyfit import hexcore_block as HB
from meshpipeline.engines.checkmesh_validity import (
    BY_DESIGN,
    defects_of,
    failed_lines,
    faults,
    in_words,
    lines_of,
    missed,
    own_words_of,
)
from meshpipeline.engines.mesher_stage import read_steps

logger = logging.getLogger(__name__)
MM = 1000.0
#: the spec's keys: the engineer's fixes at the spots; go on from the kept stages
FIXES, RESUME = "spot_fixes", "spot_resume"
#: what is kept beside the wall and the cubes: the wall stage's record, the cubes' record and what they were cut for
KEPT = "spot_kept.json"
#: the columns the last build stood on the wall: where each stands (mm) and its share of the full stack's height
COLUMNS = "spot_columns.npz"
#: the same of the build this one goes on from
COLUMNS_BEFORE = "spot_columns_before.npz"
#: the part's triangles by CAD face (mm: X, T, F), when a layer fix names faces
FACES = "spot_faces.npz"
#: in KEPT: gmsh's own extrusion was tried on this wall and its layers came out broken
GROWN_BROKEN = "grown_layers_broken"
#: the columns as built before any fix, kept for the next build; the surface a stopped fill was given
STACK, FILL_SURFACE, FILL_MADE = "spot_stack.npz", "spot_fill_surface.npz", "spot_fill_made.json"
#: the filler that was started, by name
FILL_BY = "spot_fill_by.txt"
STACK_ARRAYS = ("V", "T", "D", "s", "H", "layered", "bands", "table", "own", "ratio_edges", "cut")
#: how a place gmsh did not name was found
SUSPECT = "a guess: the filler named no place and its skin is sound; there the space is narrower than one of its cells"
MEASURED = "measured on the skin the filler was given"
#: the fills an engineer may ask for: the band by gmsh's HXT or Delaunay filler, or no cubes at all
FILLS = ("hxt", "delaunay", "tetrahedra")
#: what a mesh filled with tetrahedra alone says of itself, with its result
ALL_TETS_WORDS = "Opus chose tetrahedra at a stop, and that choice has no place: every hexahedron of the mesh is left out"
#: why an inside mesh whose layers gmsh grows (route iA) has no hexahedra
GROWN_WORDS = ("the layers are grown straight out from the wall here (builder grown_on_wall), which fills a part's inside "
               "with tetrahedra; the builder cell_by_cell leaves room for hexahedra")
#: a layer fix with no reach of its own reaches the stack's height and this many wall cells past the place (A2's reach)
REACH_CELLS = 1.5
#: a band face and a cube face are one when their middles are this close, of the band face's own size
SAME_FACE = 1e-3


def inside(spec: dict) -> bool:
    return spec.get("flow") == "internal"


def wall_file(spec: dict) -> str:
    """The wall as its stage leaves it, the file the layers and the fill start from."""
    return "bodyfit_isurface.msh" if inside(spec) else "bodyfit_surface.stl"


def fixes(spec: dict, how: str) -> list[dict]:
    return [f for f in spec.get(FIXES) or [] if f.get("how") == how]


# ------------------------------------------------------------------------------------------- kept between two builds
def _cut_for(spec: dict) -> str:
    """What the cubes were cut for: the plan, less the fixes that do not touch them."""
    skip = {FIXES, RESUME, HX.SPEC_KEY}
    return hashlib.sha256(json.dumps({k: v for k, v in spec.items() if k not in skip}, sort_keys=True,
                                     default=float).encode()).hexdigest()


def kept_wall(ws: Path, spec: dict) -> dict | None:
    """The wall stage's record of the build this one goes on from, None when the wall is to be made."""
    if not spec.get(RESUME):
        return None
    got = _kept(ws).get("surface")
    return dict(got, seconds=0.0, kept=True) if got and (ws / wall_file(spec)).is_file() else None


def filler(spec: dict) -> int:
    """gmsh's number of the volume filler the engineer chose (HXT where it chose none)."""
    fill = str((fixes(spec, "fill_with") or [{}])[-1].get("fill") or "")
    return 1 if fill == "delaunay" else 10


def filler_name(number: float) -> str:
    """The filler by gmsh's number for it."""
    return {1: "delaunay", 4: "frontal", 7: "mmg", 10: "hxt"}.get(int(number), f"gmsh's number {int(number)}")


def fill_by(gmsh, ws: Path, rec: dict, number: int) -> None:
    """The volume filler set in gmsh, and its name in the record and on disk BEFORE it starts: a fill that takes the whole
    program down with it writes no record, and the engineer chooses the next filler by which one it was."""
    gmsh.option.setNumber("Mesh.Algorithm3D", int(number))
    rec["filler_ran"] = filler_name(number)
    with contextlib.suppress(OSError):          # (then the stop says that the name is not known)
        (ws / FILL_BY).write_text(rec["filler_ran"])


def _filled_by(ws: Path) -> str:
    try:
        return (ws / FILL_BY).read_text().strip()
    except OSError:
        return ""


def kept_wrap(ws: Path, spec: dict) -> dict | None:
    """The wrap stage's record when the kept wall was wrapped, else None."""
    return (_kept(ws).get("wrap") or None) if spec.get(RESUME) else None


def _kept(ws: Path) -> dict:
    try:
        return json.loads((ws / KEPT).read_text())
    except (OSError, ValueError):
        return {}


# ------------------------------------------------------------------------------------------- the run
def run(ws: Path, spec: dict, record: dict, *, route_fn: Callable[..., dict], prepare: Callable[[], None],
        bashrc: str, threads: int, log_lines: list) -> dict | None:
    """The layers, the fill and the join, once, the way the plan and the engineer's fixes say. The entry of the mesh that
    was made (in constant/polyMesh), or None with record["spot"] saying what stopped and where. A whole mesh that misses a check
    has both: it is finished like any other, and the stop is told beside it (contracts/fix_spot.STANDS)."""
    kept = _kept(ws) if spec.get(RESUME) else {}
    made = _made_already(ws, spec)
    if made is None and (ws / COLUMNS).is_file():       # (the build before's: a stop before the layers grow has none to tell)
        (ws / COLUMNS).replace(ws / COLUMNS_BEFORE)
    cut = _cut_for(spec)
    core = kept.get("hexcore") or {}
    if made is not None or (core.get("ok") and kept.get("cut_for") == cut and (ws / HX.CORE_DIR / "core").is_dir()
                            and (ws / HX.JOIN_FILE).is_file()):
        record["hexcore"] = {**core, "seconds": 0.0, "kept": True} if core else {}
        spec[HX.SPEC_KEY] = record["hexcore"]
        HB.set_precision(ws / "system" / "controlDict")
        record["kept"] = ["wall", *(["cubes"] if core.get("ok") else []), *(["mesh"] if made is not None else [])]
    else:
        record["kept"] = ["wall"] if (record.get("surface") or {}).get("kept") else []
        prepare()
    core = record.get("hexcore") or {}
    (ws / KEPT).write_text(json.dumps({"surface": record.get("surface"), "cut_for": cut, "hexcore": core,
                                      "wrap": record.get("wrap"), GROWN_BROKEN: bool(kept.get(GROWN_BROKEN))}, default=float))
    fill = str((fixes(spec, "fill_with") or [{}])[-1].get("fill") or "")
    if made is None and core and not core.get("ok") and core.get("why") != HX.WHY_RULE and fill != "tetrahedra":
        return _stop(ws, spec, record, "cubes", str(core.get("why") or "the cubes could not be built"),
                     core.get("places_mm") or (core.get("fallback") or {}).get("places_mm") or [], log_lines)
    route = _way(spec, fill)
    asked = route
    if made is not None:
        route = str(made["entry"]["route"])
    elif route == "A" and fixes(spec, "layers"):
        route = _collapse(ws, spec)
    filler = HX.CUBES if spec.get(HX.SPEC_KEY) and fill != "tetrahedra" and route not in ("iA", "iB") else HX.TETS
    if made is not None:
        from meshpipeline.engines.bodyfit import runner as R
        r = R.weighed(ws, spec, dict(made["entry"]), made["mended"], bashrc=bashrc, t0=time.monotonic())
        log_lines.append(f"[bodyfit] route {route}: the mesh as it was made on the machine before, checked here")
    else:
        shutil.rmtree(ws / "constant" / "polyMesh", ignore_errors=True)
        for old in (FILL_SURFACE, FILL_MADE, FILL_BY, f"bodyfit_{route}.json"):              # (never the last build's word for this one)
            (ws / old).unlink(missing_ok=True)
        r = route_fn(ws, route, spec, bashrc=bashrc, threads=threads, filler=filler)
    r.update(filler=filler, filler_why=HX.WHY_CUBES if filler == HX.CUBES else HX.WHY_RULE,
             filler_words="" if filler == HX.CUBES or not core.get("ok") else
             ALL_TETS_WORDS if fill == "tetrahedra" else GROWN_WORDS)
    record["routes"].append({k: v for k, v in r.items() if k != "quality"})
    stage = _stage_record(ws, route)
    record["mends_put_back"] = mends_put_back(stage, r)
    record["layer_shapes"] = [{**r, **({"by_columns": True} if asked == "A" and route == "P" and not stage.get("as_extruded") else {})}
                              for r in stage.get("spot_layers") or []]
    if by := stage.get("filler_ran") or _filled_by(ws):         # (a step that died has no record: what it wrote before the fill)
        record["filler_ran"] = by
    if "mesh_ok" in r and not r.get("fatal"):
        log_lines.append(f"[bodyfit] route {route}: " + ("mesh OK" if r.get("mesh_ok") else "checks missed" if missed(r) else
                                                         "mesh OK, its layer cells long by design"))
        if missed(r):
            _bad_cells(ws, spec, record, r, log_lines)
            if not FX.stands(record["spot"]):
                return None
        else:
            (ws / FILL_SURFACE).unlink(missing_ok=True)
        if inside(spec):
            from meshpipeline.engines.bodyfit import openings_flat as OF
            record["openings"] = OF.measure(ws, spec)
            why, pts = OF.off_words(record["openings"])
            if why:
                return _stop(ws, spec, record, "openings_off", why, pts, log_lines, every=True)
        return r
    if "mesh_ok" in r:
        return _bad_cells(ws, spec, record, r, log_lines)
    why = str(r.get("why") or "it stopped")
    if r.get("at_step") == "to_openfoam":      # (the program that writes the finished cells as OpenFOAM's mesh)
        return _stop(ws, spec, record, "to_openfoam", why, [], log_lines)
    if r.get("stopped"):
        got = {} if r["stopped"] == "memory" else _silent_fill(ws, spec, gaps=True)
        return _stop(ws, spec, record, "memory" if r["stopped"] == "memory" else "fill" if got else "quiet", why,
                     got.get("fill_points_mm") or [], log_lines, crossings=got.get("stop_crossings"),
                     skin_faults=got.get("skin_faults"), **{k: (got.get("fill_place") or {}).get(k) for k in ("suspected", "found_by", "gaps_mm")})
    if not stage and "mesh_ok" not in r:
        # THE STEP DIED WITH NO WORD OF ITS OWN (its threads, its memory, the system): what it was given is on disk, and measured
        why = _died(why)
        try:
            made = json.loads((ws / FILL_MADE).read_text())
        except (OSError, ValueError):
            made = {}
        if made:
            return _stop(ws, spec, record, "fill", f"the fill was made ({made['cells']:,} cells), and {made['in']}, which works on every "
                         f"fill, ended the whole step: {why}. The fill was lost with it; where in it is not known", [], log_lines)
        got = _silent_fill(ws, spec, gaps=False)            # (it was ended: where it stood is not known)
        if got and _filled_by(ws):
            why += _stood_before(spec, record, route, got)
        # (the step it noted last says which one it died in: between the layers and the fill there is no surface on disk yet)
        noted = next((str(s["key"]) for s in reversed(read_steps(ws)[0])), "")
        return _stop(ws, spec, record, "fill" if got or noted in ("cells", "volume") else "layers", why, got.get("fill_points_mm") or [], log_lines,
                     crossings=got.get("stop_crossings"), skin_faults=got.get("skin_faults"),
                     **{k: (got.get("fill_place") or {}).get(k) for k in ("suspected", "found_by")})
    if why.startswith("hex core: "):
        return _stop(ws, spec, record, "join", why[len("hex core: "):], join_places(ws), log_lines, every=True)
    if r.get("p_stitch_cells") or r.get("p_stitch_room_gb") or stage.get("p_memory_room_gb", 1e9) < stage.get(
            "p_memory_estimate_gb", 0.0):
        return _stop(ws, spec, record, "memory", why, [], log_lines, layers_that_fit=stage.get("spot_layers_fit"))
    from meshpipeline.engines.bodyfit.bodyfit_mesh import LAYERS_FOLD
    if stage.get(LAYERS_FOLD):
        _grown_broken(ws)
    kind = "layers" if stage.get(LAYERS_FOLD) else "fill" if stage.get("fill_threads") or route == "iB" else "layers"
    pts = stage.get("fill_points_mm") or []
    if not pts and stage.get("crossing_at_mm"):
        pts = stage["crossing_at_mm"]
    return _stop(ws, spec, record, kind, why, pts, log_lines, crossings=stage.get("stop_crossings"),
                 every=bool((stage.get("fill_place") or {}).get("every_fault")),
                 skin_faults=stage.get("skin_faults") if pts is stage.get("fill_points_mm") else None,
                 **{k: (stage.get("fill_place") or {}).get(k) for k in ("suspected", "found_by", "gaps_mm")})


def mends_put_back(stage: dict, r: dict) -> list[str]:
    """The finishing passes every mesh goes through that broke or made it worse, each in one sentence: the mesh from before it
    stands, and what it would have mended is still there to be found."""
    skew = r.get("skew_mend") or {}
    got = (("squaring the steep faces of the fill", (stage.get("fill_straightened") or {}).get("put_back")),
           ("gmsh's own optimiser", next((x.get("stopped") for x in stage.get("fill_quality_pass") or [] if x.get("stopped")), None)),
           ("mending the flat cells of the fill", next((x.get("put_back") for x in stage.get("band_flat_mend") or [] if x.get("put_back")), None)),
           ("squaring the highly skewed faces", skew.get("put_back")),
           ("squaring the faces past the angle limit", (skew.get("band_mend") or {}).get("put_back")))
    return [f"{what} did not come out ({why}): the mesh from before it was put back" for what, why in got if why]


def _way(spec: dict, fill: str) -> str:
    """The plan's one way of growing the layers: the engineer's builder where named, else the hex core's own columns
    (their heights are set spot by spot; gmsh's extrusion has one stack for the whole wall)."""
    if inside(spec):
        if int(spec.get("layers") or 0) <= 0:
            return "iB"
        if spec.get("layer_route") == "A" and not fixes(spec, "layers") and not fixes(spec, "columns"):
            return "iA"
        return "iP1" if fill == "delaunay" else "iP"
    if int(spec.get("layers") or 0) <= 0:
        return "T1" if fill == "delaunay" else "T"
    if spec.get("layer_route") == "A" and not spec.get("ground") and not spec.get("layer_groups") and not fixes(spec, "columns"):
        return "A"
    return "P1" if fill == "delaunay" else "P"


def _stage_record(ws: Path, route: str) -> dict:
    try:
        return json.loads((ws / f"bodyfit_{route}.json").read_text())
    except (OSError, ValueError):
        return {}


def note_heights(ws: Path, stack, spec: dict) -> None:
    whole = float(stack.H[-1]) or 1.0
    note_columns(ws, spec, stack.V, stack.T, stack.s if stack.cut is None else stack.heights(np.arange(len(stack.V)))[:, -1] / whole,
                 stack.H, layers=stack.counts())


def note_columns(ws: Path, spec: dict, V: np.ndarray, T: np.ndarray, s: np.ndarray, H: np.ndarray, *,
                 layers: np.ndarray | None = None, way: np.ndarray | None = None) -> None:
    """The columns as they are extruded, whichever way they are grown: the wall they stand on (mm), each one's top as a share
    of the full stack's height, that stack's levels (mm), and how many layers each holds (gmsh's extrusion: all of them).
    `way`: where gmsh is told to put each, as long as it leans (prism_layers.LayerStack's D)."""
    np.savez_compressed(ws / COLUMNS, V=V, T=T, s=s, H=np.asarray(H, float),
                        layers=np.where(np.asarray(s) > 0, len(H) - 1, 0) if layers is None else layers,
                        **({} if way is None else {"D": way}))


def read_columns(ws: Path, name: str = COLUMNS) -> dict[str, np.ndarray] | None:
    """The columns a build stood on its wall, None when it kept none."""
    try:
        with np.load(ws / name) as z:
            return {k: z[k] for k in ("V", "T", "s", "H", "layers", "D") if k in z.files}
    except (OSError, ValueError, KeyError):
        return None


def note_tops(ws: Path, gmsh, base: int, top: int) -> None:
    """WHERE GMSH'S OWN EXTRUSION PUT EACH COLUMN, kept with the columns (`D`, the way each one stands): the build after this
    one can then take layers away at one place and leave every other column where it was. Read once gmsh has made the
    layers' top (its triangles are the wall's, one for one); not kept where they do not match."""
    was = read_columns(ws)
    m = gmsh.model.mesh
    tags, xyz, _p = m.getNodes()
    if was is None or not len(tags):
        return
    X = np.zeros((int(max(tags)) + 1, 3))
    X[np.asarray(tags, np.int64)] = np.asarray(xyz, float).reshape(-1, 3)
    on, up = (np.asarray(m.getElementsByType(2, f)[1], np.int64).reshape(-1, 3) for f in (base, top))
    ids = np.asarray(m.getNodes(2, base, includeBoundary=True)[0], np.int64)
    if len(on) != len(up) or len(ids) != len(was["V"]):
        return
    full = float(was["H"][-1])
    for turn in ([0, 1, 2], [0, 2, 1]):
        over = np.full(len(X), -1, np.int64)
        over[on.ravel()] = up[:, turn].ravel()
        way = X[over[ids]] - X[ids]
        far = np.linalg.norm(way, axis=1)
        # (each column's height as gmsh made it: at five of the fan's 153,956 nodes not the one it was given, by up to 15%)
        if np.array_equal(over[on], up[:, turn]) and (over[ids] >= 0).all():
            # (a column that leans is longer than it is high: as long as it was told to)
            lean = np.maximum(np.linalg.norm(was["D"], axis=1), 1.0) if "D" in was else np.ones(len(far))
            np.savez_compressed(ws / COLUMNS, **{**was, "s": far / (full * lean), "D": way / np.maximum(far, 1e-300)[:, None] * lean[:, None]})
            return


def as_extruded(ws: Path, spec: dict, V: np.ndarray, T: np.ndarray):
    """The columns gmsh extruded on this wall, each where it stood (note_tops), for a fix that changes the layers at a place: also
    where some of them came out broken - those are mended where the fix is made, never by growing the whole wall again unasked
    (nearly all of a part's columns once changed for a fix at one place). None when they were not kept."""
    if (k := _same_wall(ws, spec, V)) is None or inside(spec):
        return None
    was = read_columns(ws, COLUMNS_BEFORE) or {}
    if "D" not in was:
        return None
    from meshpipeline.engines.bodyfit import prism_layers as PL
    s = was["s"][k]
    return PL.LayerStack(V=V, T=T, D=was["D"][k], s=s, H=was["H"], layered=(s[T] > 0).any(axis=1))


def grown_by_gmsh(ws: Path, spec: dict, V: np.ndarray) -> np.ndarray | None:
    """FEWER LAYERS AT ONE PLACE OF A WALL WHOSE LAYERS GMSH EXTRUDED: that extrusion has one count for the whole wall, so
    where its own columns cannot be taken over (as_extruded) they are built one by one, each no higher than gmsh had it (a
    share of the stack per node). None: the plan builds column by column anyway."""
    k = _same_wall(ws, spec, V)
    return None if k is None else read_columns(ws, COLUMNS_BEFORE)["s"][k]      # type: ignore[index]


def _same_wall(ws: Path, spec: dict, V: np.ndarray) -> np.ndarray | None:
    """Each of these nodes' column in the build before, when gmsh extruded them on this same wall and a fix changes layers."""
    if spec.get("layer_route") != "A" or not fixes(spec, "layers") or fixes(spec, "columns"):
        return None
    was = read_columns(ws, COLUMNS_BEFORE)
    if was is None or len(was["V"]) != len(V):
        return None
    from scipy.spatial import cKDTree
    d, k = cKDTree(was["V"]).query(V)
    return k if float(d.max(initial=0.0)) <= 1e-6 * float(np.linalg.norm(np.ptp(V, axis=0))) else None


def wall_nodes(ws: Path) -> tuple[np.ndarray, np.ndarray]:
    """The wall's nodes and triangles (mm) as the layers stand on them."""
    try:
        with np.load(ws / COLUMNS) as z:
            return z["V"], z["T"]
    except (OSError, ValueError, KeyError):
        from meshpipeline.engines.bodyfit.bodyfit_mesh import _read_wall
        return _read_wall(ws)


# ------------------------------------------------------------------------------------------- the columns, built once
def _stack_key(ws: Path, spec: dict) -> str:
    """What the columns were built for: the wall's own bytes and the plan, less the fixes and where the cubes stand."""
    h = hashlib.sha256((ws / wall_file(spec)).read_bytes())
    skip = {FIXES, RESUME, HX.SPEC_KEY, "regions"}
    h.update(json.dumps({k: v for k, v in spec.items() if k not in skip}, sort_keys=True, default=float).encode())
    return h.hexdigest()


def kept_stack(ws: Path, spec: dict):
    """(the columns as built before any fix, their record) of the build this one goes on from, None to build them. On
    the jet engine (b002_010, 363,270 columns) they took five of a stop's eight minutes, the same columns each time."""
    if not spec.get(RESUME):
        return None
    from meshpipeline.engines.bodyfit import prism_layers as PL
    try:
        with np.load(ws / STACK) as z:
            if str(z["key"]) != _stack_key(ws, spec):
                return None
            rec = json.loads(str(z["rec"]))
            if rec.get("as_extruded") and fixes(spec, "columns"):
                return None
            got = {k: z[k] for k in STACK_ARRAYS if k in z.files}
            return PL.LayerStack(**got, stepped=bool(z["stepped"])), rec
    except (OSError, KeyError, ValueError, TypeError):
        return None


def keep_stack(ws: Path, spec: dict, stack, rec: dict) -> None:
    if stack.meets:
        return
    try:
        np.savez(ws / STACK, key=_stack_key(ws, spec), rec=json.dumps(rec, default=float), stepped=stack.stepped,
                 **{k: v for k in STACK_ARRAYS if (v := getattr(stack, k)) is not None})
    except (OSError, TypeError, ValueError):
        logger.warning("bodyfit: the columns were not kept", exc_info=True)
        (ws / STACK).unlink(missing_ok=True)


# ------------------------------------------------------------------------------------------- a stop with no place named
def note_fill_surface(ws: Path, X: np.ndarray, T: np.ndarray, rec: dict, skin: dict | None = None) -> None:
    """The surface the fill is given (mm), written before it starts: a stop's place is looked for on it when the fill
    itself never came back to say one, and the pictures of the spot are drawn from it. `skin` (fill_skin.of): the part of it
    round the space to fill, where it is known apart."""
    try:
        rows = [np.asarray(F, np.int64) for F in (T, *((skin["T"], skin["Q"]) if skin else ()))]
        used, inv = np.unique(np.concatenate([F.ravel() for F in rows]), return_inverse=True)
        T, *rest = (n.reshape(F.shape) for n, F in zip(np.split(inv.ravel(), np.cumsum([F.size for F in rows])[:-1]), rows, strict=True))
        np.savez(ws / FILL_SURFACE, X=np.asarray(X, float)[used], T=T, **({"skin_T": rest[0], "skin_Q": rest[1]} if rest else {}))
    except (OSError, ValueError, IndexError) as exc:
        rec["fill_surface_why"] = f"{type(exc).__name__}: {str(exc)[:120]}"


def _died(why: str) -> str:
    """`why` of a step that ended with no word of its own, with the system's name for the signal that ended it. Whether the
    program crashed or was ended by something else the signal alone does not say, so neither is claimed."""
    m = re.search(r"\(exit (?:-|128\+)(\d+)\)", why)
    try:
        return why if m is None else (f"{why[:m.end()]}: its program ended on signal {signal.Signals(int(m[1])).name} "
                                      f"({signal.strsignal(int(m[1]))}){why[m.end():]}")
    except ValueError:
        return why


def _stood_before(spec: dict, record: dict, route: str, got: dict) -> str:
    """What was made before a fill that ended with no word of its own, and what the look at the surface it was given (`got`,
    _silent_fill) says of it: a sound one is said to be sound, so that the wall and the layers are not blamed for it."""
    made = ["the wall", *(["the cubes"] if (record.get("hexcore") or {}).get("ok") else []),
            *(["the layers"] if int(spec.get("layers") or 0) > 0 and not grown_whole(spec) and route.strip("i1") == "P" else [])]
    had = f". Made before it: {', '.join(made)}. Only the fill ended"
    if got.get("skin_faults") or got.get("skin_why"):
        return had
    return had + ("; the surface it was given is closed and none of its triangles cross" if got.get("skin_whole") else
                  "; no triangles of the surface it was given cross")


def note_made(ws: Path, cells: int, passing: str) -> None:
    """The fill is made and this pass of every mesh works on it now: on disk, so that a pass that takes the whole step down
    with it (a crash inside gmsh) is told as that, never as a fill that failed."""
    with contextlib.suppress(OSError):
        (ws / FILL_MADE).write_text(json.dumps({"cells": int(cells), "in": passing}))


def _into_the_fluid(X: np.ndarray, T: np.ndarray, N: np.ndarray) -> np.ndarray:
    """+1 or -1 for each triangle: which way its normal `N` turns to face the space being filled. Each closed piece is
    the outside of that space (the join, a passage's wall) or a body in it: a piece inside another's box is a body."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    m = len(X)
    E = np.concatenate([T[:, [0, 1]], T[:, [1, 2]]])
    _k, lab = connected_components(coo_matrix((np.ones(len(E)), (E[:, 0], E[:, 1])), shape=(m, m)), directed=False)
    who = lab[T[:, 0]]
    ids, who = np.unique(who, return_inverse=True)
    C = X[T].mean(axis=1)
    vol = np.bincount(who, weights=(C * N).sum(axis=1), minlength=len(ids))
    lo, hi = np.full((len(ids), 3), np.inf), np.full((len(ids), 3), -np.inf)
    for c in range(3):
        np.minimum.at(lo, who, X[T[:, c]])
        np.maximum.at(hi, who, X[T[:, c]])
    body = np.array([bool(((lo < lo[i]).all(axis=1) & (hi > hi[i]).all(axis=1)).any()) for i in range(len(ids))])
    sign = np.where((vol >= 0) == body, 1.0, -1.0)
    return sign[who]


def narrow_gaps(X: np.ndarray, T: np.ndarray) -> list[tuple[list[float], float, float]]:
    """Where the space inside a closed surface is narrower than one cell of the size the surface has there: two sheets of it
    that face each other, (the place, the gap, the cell there), mm, the narrowest for its cells first. The surface is the one the
    fill was given, so the layers are out of the gap already. [] where every gap has room for a cell."""
    from scipy.spatial import cKDTree
    X, T = np.asarray(X, float), np.asarray(T, np.int64)
    P = X[T]
    N = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
    size = np.maximum(np.linalg.norm(P - np.roll(P, -1, axis=1), axis=2).mean(axis=1), 1e-300)
    N = N * _into_the_fluid(X, T, N)[:, None]
    n = N / np.maximum(np.linalg.norm(N, axis=1), 1e-300)[:, None]
    mid = P.mean(axis=1)
    # the nearest triangle that shares no corner and faces the other way
    k = min(24, len(T))
    d, j = cKDTree(mid).query(mid, k=k)
    d, j = d.reshape(len(T), k), j.reshape(len(T), k)
    shares = np.zeros_like(j, dtype=bool)
    for c in range(3):
        shares |= (T[j] == T[:, c][:, None, None]).any(axis=2)
    against = (n[j] * n[:, None, :]).sum(axis=2) < -0.2
    gap = ((mid[j] - mid[:, None, :]) * n[:, None, :]).sum(axis=2)
    gap = np.where(~shares & against & (d <= 2.0 * size[:, None]) & (gap > 0), gap, np.inf).min(axis=1)
    narrow = np.flatnonzero(gap < size)
    most, out = PLACES.few(len(T)), []          # (as many as a stop tells of so many)
    for i in narrow[np.argsort((gap / size)[narrow], kind="stable")][:2000]:
        if all(np.linalg.norm(mid[i] - mid[q]) > 4.0 * size[i] for q in out):
            out.append(int(i))
        if len(out) >= most:
            break
    return [(mid[i].tolist(), float(gap[i]), float(size[i])) for i in out]


def name_a_place(ws: Path, spec: dict, rec: dict, X: np.ndarray, T: np.ndarray, skin: dict | None = None, *, gaps: bool = True) -> None:
    """WHERE A FILLER STOPPED, FOR EVERY FILL: first the skin it was given is MEASURED (fill_skin): its open edges, the edges of
    more than two triangles, the triangles that cross. Any of them are the places, each with what it is and what it lies on (and
    with the places gmsh named in words). On a sound skin the places gmsh named stand; where it named none, the gaps with
    no room for one cell are given as what they are, a guess with its measure (`gaps`; 22 Dec: a triangle missing in a bore, and
    four guessed places 100 mm from it). Where there is none, no place is known."""
    from meshpipeline.engines.bodyfit import fill_skin as FS
    note_fill_surface(ws, X, T, rec, skin)
    if not len(T):
        return
    named, by = rec.get("fill_points_mm") or [], (rec.get("fill_place") or {}).get("found_by")
    try:
        at, what, corners = FS.faults(X, T, skin, rec)
    except Exception as exc:  # noqa: BLE001 - a look that fails is said; the stop stands
        rec["skin_why"] = f"{type(exc).__name__}: {exc}"
        at, what, corners = np.zeros((0, 3)), [], np.zeros((0, 3, 3))
    if len(at):
        on = FS.lies_on(ws, corners)
        said = named if by == "gmsh's words" else []
        rec["skin_faults"] = [[w, o] for w, o in zip(what, on, strict=True)] + [["place gmsh named", ""]] * len(said)
        rec["fill_points_mm"] = [[round(float(v), 6) for v in p] for p in [*at.tolist(), *said]]
        rec["fill_place"] = {"found_by": MEASURED, "points": len(rec["fill_points_mm"]), "every_fault": True}
        return
    if named or not gaps:
        return
    try:
        got = narrow_gaps(X, T)
    except Exception as exc:  # noqa: BLE001 - as above
        rec["gaps_why"] = f"{type(exc).__name__}: {exc}"
        return
    if got:
        rec["fill_points_mm"] = [[round(float(v), 6) for v in p] for p, _g, _c in got]
        rec["fill_place"] = {"found_by": SUSPECT, "points": len(got), "suspected": True, "every_fault": False,
                             "gaps_mm": [[round(g, 4), round(c, 4)] for _p, g, c in got]}


def _silent_fill(ws: Path, spec: dict, *, gaps: bool) -> dict:
    """What is measured of the surface a fill was given (written as it started), for one that ended with no word of its own:
    name_a_place, without its guess where the program was ended (`gaps`). {} when the step had not come to the fill yet."""
    try:
        with np.load(ws / FILL_SURFACE) as z:
            X, T = z["X"], z["T"]
            skin = {"T": z["skin_T"], "Q": z["skin_Q"]} if "skin_T" in z.files else None
    except (OSError, ValueError, KeyError):
        return {}
    rec: dict = {"fill": True}
    name_a_place(ws, spec, rec, X, T, skin, gaps=gaps)
    return {**rec, "skin_whole": skin is not None}


def _heights_at(ws: Path, pts: Any, wall_mm: float) -> list[float]:
    """The layers' height at each place as a share of the full stack: the tallest column within a wall cell of it (0: no
    layers there). The nearest alone read 0 where the ones beside it stood up and crossed (22 Dec)."""
    from scipy.spatial import cKDTree
    try:
        with np.load(ws / COLUMNS) as z:
            V, s = z["V"], z["s"]
    except (OSError, ValueError, KeyError):
        return []
    if not len(pts) or not len(V):
        return []
    tree, P = cKDTree(V), np.asarray(pts, dtype=float).reshape(-1, 3)
    near = tree.query(P)[1]
    return [round(float(s[[*at, n]].max()), 3) for at, n in zip(tree.query_ball_point(P, wall_mm), near, strict=True)]


def _stop(ws: Path, spec: dict, record: dict, kind: str, why: str, pts: Any, log_lines: list, *, every: bool = False, **more: Any) -> None:
    """The stop in the record. `every`: the places are all the faults there are - the step looked everywhere, and did not end
    at the first one it met."""
    pts = [[round(float(x), 4) for x in p] for p in np.asarray(pts, dtype=float).reshape(-1, 3)] if len(pts) else []
    share = _heights_at(ws, pts, float(spec.get("wall_m") or 0.0) * MM)
    unknown = ("this part is built with no layers" if int(spec.get("layers") or 0) <= 0 else
               "it stopped before the layers were grown" if kind == "cubes" else "their heights were not kept") \
        if pts and not share else ""
    record["spot"] = {"kind": kind, "why": why, "count": len(pts), "at_mm": pts, "kept": _on_hand(ws, record),
                      "layer_share": share, "layer_share_unknown": unknown, "filled_with": record.get("filler_ran") or "",
                      "every_fault": bool(every and pts),
                      **({"grown_by": "gmsh"} if grown_whole(spec) else {}),
                      **({"every_column_again": True} if grown_whole(spec) and inside(spec) else {}),
                      **{k: v for k, v in more.items() if v}}
    log_lines.append(f"[bodyfit] stopped at the {kind}: {why}")


def _on_hand(ws: Path, record: dict) -> list[str]:
    return ["wall"] + (["cubes"] if (record.get("hexcore") or {}).get("ok") and (ws / HX.JOIN_FILE).is_file() else [])


def _grown_broken(ws: Path) -> None:
    (ws / KEPT).write_text(json.dumps({**_kept(ws), GROWN_BROKEN: True}, default=float))


def _bad_cells(ws: Path, spec: dict, record: dict, r: dict, log_lines: list) -> None:
    """ONE BAD CELL IS A STOP AT THAT CELL (Areen, 22 Dec: "one bad cell in the fill: a stop at that cell"). A mesh was made and
    some of its cells are broken, or miss a check of OpenFOAM's: every one of them with its place and how bad it is, in the
    layers or in the fill. The mesh stays where it is: one whose cells are all whole is finished and measured with the stop beside
    it (contracts/fix_spot.STANDS), one with broken cells is not. Nothing is made another way here."""
    from meshpipeline.engines.bodyfit import bad_cells as BC
    try:
        log = (ws / "log.checkMesh").read_text(errors="replace")
    except OSError:
        log = ""
    # (what holds it back, by the one reading of it: the lines of its own log, the record's names where there is none)
    checked = {**(r.get("quality") or {}), **r, "checkmesh_failed": failed_lines(log)}
    fatal = faults(checked)
    said = [x for x in BC.failed_checks(log) if BY_DESIGN not in x[0].lower()]
    names = [s for _words, sets in said for s in sets]
    # (with a line nobody listed, the set checkMesh wrote for it)
    broken = [s for words, sets in said for s in sets if s in BC.BROKEN or defects_of(words) == [own_words_of(words)]]
    try:
        rows = BC.missed(ws, broken if fatal and broken else names)
    except (OSError, ValueError, IndexError, MemoryError) as exc:
        logger.warning("bodyfit: the bad cells were not placed", exc_info=True)
        rows, record["bad_cells_why"] = [], f"{type(exc).__name__}: {exc}"
    places = np.concatenate([x["at_m"] for x in rows]) if rows else np.zeros((0, 3))
    misses = [[x["set"], None if "value" not in x or not np.isfinite(x["value"][k]) else float(f"{x['value'][k]:.6g}")]
              for x in rows for k in range(len(x["at_m"]))]
    inside: dict[str, int] = {}
    if len(places):
        try:
            tris = HB.read_binary_stl(ws / "bodyfit_surface.stl") / MM       # (inside with no cubes: not written)
            stack = HB._fill_stack(ws, spec, places)
            fill = np.asarray(HX.in_fill(HB.WallDistance(tris)(places), stack), dtype=bool)
            inside = {"in_the_layers": int((~fill).sum()), "in_the_fill": int(fill.sum())}
        except (OSError, ValueError):
            inside = {}
    if fatal and r.get("route") in ("A", "A2") and inside.get("in_the_layers"):
        _grown_broken(ws)
    unmeasured = bool(r.get("check_unmeasured") or (r.get("quality") or {}).get("check_unmeasured"))
    why = ("the mesh is made, and its check did not finish, so what is wrong in it is not known: " + ", ".join(fatal) if unmeasured else
           in_words(fatal) if fatal else
           "every cell of the mesh is whole, and it misses "
           + (f"{len(said)} of OpenFOAM's checks: " + "; ".join(words.rstrip(".") for words, _sets in said) if said else
              ", ".join(x for x in lines_of(checked) if BY_DESIGN not in x.lower())))
    return _stop(ws, spec, record, "cells", why, places * MM, log_lines, every=True, checks={x["set"]: len(x["at_m"]) for x in rows}, misses=misses,
                 **{FX.STANDS: not fatal and not unmeasured}, **inside)


def all_tets(spec: dict) -> bool:
    """Whether the hexahedra were left out of this whole mesh because Opus chose tetrahedra at a stop (the last fill asked)."""
    return str((fixes(spec, "fill_with") or [{}])[-1].get("fill") or "") == "tetrahedra"


#: in a plan that goes on where its last run ended: the mesh was made, and its check ran out of that machine's memory. What
#: is run is the check (runner.weighed), with the entry of the way that made the mesh and its mend
CHECK_NEXT = "_check_next"


def _made_already(ws: Path, spec: dict) -> dict | None:
    """CHECK_NEXT of this plan, when the mesh it speaks of is here. Said once: a case made from this one is a mesh of its own."""
    made = spec.pop(CHECK_NEXT, None)
    if made is None:
        return None
    from meshpipeline.engines.bodyfit import plan as P
    P.write_spec(ws, spec)
    return made if spec.get(RESUME) and (ws / "constant" / "polyMesh" / "owner").is_file() else None


def for_the_next(ws: Path) -> list[Path]:
    """What a build keeps only for the one that goes on from it, in its own case and in those of its separate spaces: the cubes, the
    wall as it was joined, the spaces' own meshes. None of it is the mesh, so none of it is handed over."""
    from meshpipeline.engines.bodyfit import wall_spot as WSP
    names, spaces = (HX.CORE_DIR, HX.JOIN_FILE, KEPT, WSP.JOINED, WSP.KEPT), [p for p in Path(ws).glob("_spaces/*") if p.is_dir()]
    return [p for p in (*(d / n for d in (Path(ws), *spaces) for n in names), *(d / "constant" for d in spaces)) if p.exists()]


def join_places(ws: Path) -> list[list[float]]:
    """Where the band's faces and the cubes' do not meet at the join (mm): the faces of either side with none on the
    other, from the two join patches a stopped stitch leaves. [] when the mesh does not hold both."""
    from scipy.spatial import cKDTree

    from meshpipeline.engines.bodyfit.polymesh_surface import read_boundary_faces, read_points
    pm = ws / "constant" / "polyMesh"
    try:
        patches = {p["name"]: p for p in HB.read_boundary(pm)}
        P = np.asarray(read_points(pm), dtype=float) * MM
        side = []
        for name in (HX.JOIN_CORE, HX.JOIN_BAND):
            p = patches[name]
            F = read_boundary_faces(pm, int(p["startFace"]), int(p["nFaces"]))
            side.append((np.array([P[f].mean(axis=0) for f in F]).reshape(-1, 3),
                         np.array([np.ptp(P[f], axis=0).max() for f in F])))
    except (OSError, ValueError, KeyError):
        return []
    out = []
    for (a, h), (b, _h) in ((side[0], side[1]), (side[1], side[0])):
        if len(a) and len(b):
            d, _i = cKDTree(b).query(a)
            out.append(a[d > SAME_FACE * h])
    return np.concatenate(out).tolist() if out else []


# ------------------------------------------------------------------------------------------- the engineer's layers there
def _collapse(ws: Path, spec: dict) -> str:
    """The engineer's thinner layers for gmsh's own extrusion, each place with its own reach and height (route A2,
    bodyfit_mesh._collapse). That extrusion has one count of layers for the whole wall and none of its columns can be
    left out: fewer layers or none at a place are made on its columns as they stand (route P, as_extruded), and so is any
    fix once its layers came out broken - it does not see its columns cross, whatever their height."""
    from meshpipeline.engines.bodyfit import bodyfit_mesh as BM
    got = [f for f in fixes(spec, "layers") if _asks(f)]
    if _kept(ws).get(GROWN_BROKEN) or not by_gmsh(got):
        return "P"
    (ws / BM.COLLAPSE_FILE).write_text(json.dumps({"fixes": [
        {**f, "places": [[*map(float, x[:3]), reach(spec, x), float(x[4])] for x in f.get("places") or []]}
        for f in got]}))
    return "A2"


def _asks(f: dict) -> bool:
    return bool(f.get("places") or f.get("boxes") or f.get("faces"))


def by_gmsh(got: list[dict]) -> bool:
    """Whether gmsh's own extrusion can make every one of these layer fixes: heights alone, none so thin that it is none."""
    from meshpipeline.engines.bodyfit import bodyfit_mesh as BM
    return not any(f.get("count") or any(h < BM.MIN_SCALE for h in heights_asked(f)) for f in got)


def heights_asked(f: dict) -> list[float]:
    return [float(x[-1]) for x in [*(f.get("places") or []), *(f.get("boxes") or [])]] \
        + ([float(f.get("height") or 0.0)] if f.get("faces") else [])


def least_height(ws: Path, spec: dict, got: list[dict]) -> float:
    """The thinnest stack these layer fixes can be built with, as a share of the full one: under it a column has none."""
    from meshpipeline.engines.bodyfit import bodyfit_mesh as BM
    from meshpipeline.engines.bodyfit import prism_layers as PL
    return BM.MIN_SCALE if not inside(spec) and grown_whole(spec) and by_gmsh(got) and not _kept(ws).get(GROWN_BROKEN) else PL.MIN_SCALE


def grown_whole(spec: dict) -> bool:
    """Whether gmsh's own extrusion grew this plan's layers (one count for the whole wall), before any fix at a place."""
    return _way({**spec, FIXES: fixes(spec, "columns")}, "") in ("A", "iA")


def aims(faces: Path, spec: dict, f: dict, V: np.ndarray, T: np.ndarray, H: np.ndarray) -> tuple[np.ndarray, list[dict]]:
    """WHERE A LAYER FIX REACHES, for every way the columns are grown and for what the engineer is told: the share of the
    full stack asked of each wall node (inf where it asks nothing; 1 where it asks a count, which leaves each layer its
    height) - its balls, its boxes, its CAD faces (read from the file `faces`) - and the places that hold no node of their
    own, each with the nearest one taken for it and how far off that is (mm)."""
    from scipy.spatial import cKDTree
    n = int(f.get("count") or 0)

    def share(x: Any) -> float:
        return 1.0 if n else float(x)
    to, far = np.full(len(V), np.inf), []
    tree = cKDTree(V)

    def put(at: Any, middle: Any, to_share: float) -> None:
        if not len(at):
            d, k = tree.query(middle)
            at = [int(k)]
            far.append({"at_mm": [round(float(v), 4) for v in middle], "nearest_node_mm": round(float(d), 4)})
        to[at] = np.minimum(to[at], to_share)
    for x in f.get("places") or []:
        p = np.asarray(x[:3], dtype=float)
        put(tree.query_ball_point(p, reach(spec, x)), p, share(x[4]))
    for b in f.get("boxes") or []:
        lo, hi = np.asarray(b[:3], float), np.asarray(b[3:6], float)
        put(np.flatnonzero(((V >= lo) & (V <= hi)).all(axis=1)), (lo + hi) / 2, share(b[6]))
    if f.get("faces"):
        on = on_faces(faces, f["faces"], V, T)
        to[on] = np.minimum(to[on], share(f.get("height") or 0.0))
    return to, far


def on_faces(npz: Path, faces: list[str], V: np.ndarray, T: np.ndarray) -> np.ndarray:
    """The wall nodes standing on these CAD faces of the part (`npz`: its triangles by face)."""
    from meshpipeline.engines.cfd_layers_here import on_picked
    with np.load(npz) as z:
        X, t, F = np.asarray(z["X"], float), z["T"], z["F"]
    picked = X[t[np.isin(F, [int(f[1:]) for f in faces])]]
    on = on_picked(V[T], picked, diag=float(np.linalg.norm(np.ptp(X, axis=0))) or 1.0)
    return np.unique(T[on])


def reach(spec: dict, row: list) -> float:
    """How far round its place a layer row reaches (mm)."""
    if len(row) > 3 and row[3]:
        return float(row[3])
    from meshpipeline.engines.bodyfit import plan as P
    n = int(spec.get("layers") or 0)
    return (P.stack_height(float(spec["first_m"]), float(spec.get("layer_growth") or 1.2), n)
            + REACH_CELLS * float(spec["wall_m"])) * MM


def shape(ws: Path, stack, spec: dict, rec: dict) -> None:
    """The engineer's layers at the spots, on the stack as built: every column within reach of a place at most the
    height asked there (0: none) or the first of its layers (a count), its neighbours stepped to it; every other column as
    it was."""
    from meshpipeline.engines.bodyfit import prism_layers as PL
    rows = []
    for f in fixes(spec, "layers"):
        if not _asks(f) or stack.n == 0:
            continue
        before, held, n = stack.s.copy(), stack.counts(), int(f.get("count") or 0)
        to, far = aims(ws / FACES, spec, f, stack.V, stack.T, stack.H)
        hit = np.isfinite(to) & (held > n if n else stack.s > to)
        if n and hit.any():
            PL.cut_to(stack, np.flatnonzero(hit), n)
        elif not n:
            PL.set_scale(stack, hit, to[hit])
        changed = (np.abs(stack.s - before) > 1e-12) | (stack.counts() != held)
        rows.append({"id": f.get("id"), "columns": int(hit.sum()), "lower_already": int((np.isfinite(to) & ~hit).sum()), "tapered": int((changed & ~hit).sum()),
                     "of": int((before > 0).sum()), "bare_now": int(((before > 0) & (stack.s == 0)).sum()),
                     **({"nearest_taken": far} if far else {})})
    if rows:
        rec["spot_layers"] = rows


__all__ = ["ALL_TETS_WORDS", "FACES", "all_tets", "FILLS", "FILL_SURFACE", "FIXES", "KEPT", "RESUME", "COLUMNS_BEFORE", "aims", "as_extruded", "filler",
           "filler_name", "fixes", "for_the_next", "grown_by_gmsh", "grown_whole", "heights_asked", "inside", "join_places", "keep_stack", "kept_stack", "kept_wall",
           "kept_wrap", "least_height", "name_a_place", "narrow_gaps", "note_columns", "note_heights", "note_tops", "on_faces", "reach",
           "read_columns", "run", "shape", "wall_nodes"]
