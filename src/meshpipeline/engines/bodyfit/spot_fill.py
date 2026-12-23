# Responsibility: HEX CORE'S LAYERS, FILL AND JOIN STOP WHERE THEY FAIL (Areen, 22 Dec: when a step fails the build stops
#   there, keeps the good work, and Opus fixes only that spot). With spec["spots"] the plan's one way of building is run
#   once: no other route, no layers lowered or left out, no plain tetrahedra in its place. A stage that cannot finish is
#   said with its place and its reason (record["spot"]); the wall and the cubes it had made are kept for the next build.
# Owns: the run when the engineer drives (run), what is kept between two builds (KEPT), the local shapes of the layers.
# Boundaries: it chooses no fix; each fix in spec["spot_fixes"] is the engineer's (engineer/routes/hexcore_spot).
# Collaborates with: runner.py (the routes), bodyfit_mesh.py (layered_wall, volume), hexcore_block.py (core and join),
#   prism_layers.py (the columns), bad_cells.py (checkMesh's places).
from __future__ import annotations

import hashlib
import json
import logging
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from meshpipeline.engines.bodyfit import hexcore as HX
from meshpipeline.engines.bodyfit import hexcore_block as HB

logger = logging.getLogger(__name__)
MM = 1000.0
#: the spec's keys: the engineer drives; its fixes at the spots; go on from the kept stages
DRIVEN, FIXES, RESUME = "spots", "spot_fixes", "spot_resume"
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
STACK, FILL_SURFACE = "spot_stack.npz", "spot_fill_surface.npz"
STACK_ARRAYS = ("V", "T", "D", "s", "H", "layered", "bands", "table", "own", "ratio_edges")
#: how a place gmsh did not name was found
SUSPECT = "the tightest places of the surface: gmsh named none"
#: the fills an engineer may ask for: the band by gmsh's HXT or Delaunay filler, or no cubes at all
FILLS = ("hxt", "delaunay", "tetrahedra")
#: why an inside mesh whose layers gmsh grows (route iA) has no hexahedra
GROWN_WORDS = ("the layers are grown straight out from the wall here (builder grown_on_wall), which fills a part's inside "
               "with tetrahedra; the builder cell_by_cell leaves room for hexahedra")
#: a layer fix with no reach of its own reaches the stack's height and this many wall cells past the place (A2's reach)
REACH_CELLS = 1.5
#: a band face and a cube face are one when their middles are this close, of the band face's own size
SAME_FACE = 1e-3


def driven(spec: dict) -> bool:
    return bool(spec.get(DRIVEN))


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
    skip = {DRIVEN, FIXES, RESUME, HX.SPEC_KEY}
    return hashlib.sha256(json.dumps({k: v for k, v in spec.items() if k not in skip}, sort_keys=True,
                                     default=float).encode()).hexdigest()


def kept_wall(ws: Path, spec: dict) -> dict | None:
    """The wall stage's record of the build this one goes on from, None when the wall is to be made."""
    if not (driven(spec) and spec.get(RESUME)):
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


def kept_wrap(ws: Path, spec: dict) -> dict | None:
    """The wrap stage's record when the kept wall was wrapped, else None."""
    return (_kept(ws).get("wrap") or None) if driven(spec) and spec.get(RESUME) else None


def _kept(ws: Path) -> dict:
    try:
        return json.loads((ws / KEPT).read_text())
    except (OSError, ValueError):
        return {}


# ------------------------------------------------------------------------------------------- the run
def run(ws: Path, spec: dict, record: dict, *, route_fn: Callable[..., dict], prepare: Callable[[], None],
        bashrc: str, threads: int, log_lines: list) -> dict | None:
    """The layers, the fill and the join, once, the way the plan and the engineer's fixes say. The entry of the mesh that
    was made (in constant/polyMesh), or None with record["spot"] saying what stopped and where."""
    kept = _kept(ws) if spec.get(RESUME) else {}
    if (ws / COLUMNS).is_file():                # (the build before's: a stop before the layers grow has none to tell)
        (ws / COLUMNS).replace(ws / COLUMNS_BEFORE)
    cut = _cut_for(spec)
    core = kept.get("hexcore") or {}
    if core.get("ok") and kept.get("cut_for") == cut and (ws / HX.CORE_DIR / "core").is_dir() \
            and (ws / HX.JOIN_FILE).is_file():
        record["hexcore"] = {**core, "seconds": 0.0, "kept": True}
        spec[HX.SPEC_KEY] = record["hexcore"]
        HB.set_precision(ws / "system" / "controlDict")
        record["kept"] = ["wall", "cubes"]
    else:
        record["kept"] = ["wall"] if (record.get("surface") or {}).get("kept") else []
        prepare()
    core = record.get("hexcore") or {}
    (ws / KEPT).write_text(json.dumps({"surface": record.get("surface"), "cut_for": cut, "hexcore": core,
                                      "wrap": record.get("wrap"), GROWN_BROKEN: bool(kept.get(GROWN_BROKEN))}, default=float))
    fill = str((fixes(spec, "fill_with") or [{}])[-1].get("fill") or "")
    if core and not core.get("ok") and core.get("why") != HX.WHY_RULE and fill != "tetrahedra":
        return _stop(ws, spec, record, "cubes", str(core.get("why") or "the cubes could not be built"),
                     core.get("places_mm") or (core.get("fallback") or {}).get("places_mm") or [], log_lines)
    route = _way(spec, fill)
    asked = route
    if route == "A" and fixes(spec, "layers"):
        route = _collapse(ws, spec)
    filler = HX.CUBES if spec.get(HX.SPEC_KEY) and fill != "tetrahedra" and route not in ("iA", "iB") else HX.TETS
    shutil.rmtree(ws / "constant" / "polyMesh", ignore_errors=True)
    (ws / FILL_SURFACE).unlink(missing_ok=True)
    r = route_fn(ws, route, spec, bashrc=bashrc, threads=threads, filler=filler)
    r.update(filler=filler, filler_why=HX.WHY_CUBES if filler == HX.CUBES else HX.WHY_RULE,
             filler_words="" if filler == HX.CUBES or not core.get("ok") else
             "the engineer chose tetrahedra for the whole fill" if fill == "tetrahedra" else GROWN_WORDS)
    record["routes"].append({k: v for k, v in r.items() if k != "quality"})
    stage = _stage_record(ws, route)
    record["layer_shapes"] = [{**r, **({"by_columns": True} if asked == "A" and route == "P" and not stage.get("as_extruded") else {})}
                              for r in stage.get("spot_layers") or []]
    if stage.get("filler_ran"):
        record["filler_ran"] = stage["filler_ran"]
    if "mesh_ok" in r and not r.get("fatal"):
        log_lines.append(f"[bodyfit] route {route}: " + ("mesh OK" if r.get("mesh_ok") else "checks missed"))
        (ws / FILL_SURFACE).unlink(missing_ok=True)
        if inside(spec):
            from meshpipeline.engines.bodyfit import openings_flat as OF
            record["openings"] = OF.measure(ws, spec)
            why, pts = OF.off_words(record["openings"])
            if why:
                return _stop(ws, spec, record, "openings_off", why, pts, log_lines)
        return r
    if "mesh_ok" in r:
        return _broken_cells(ws, spec, record, r, log_lines)
    why = str(r.get("why") or "it stopped")
    if r.get("stopped"):
        got = {} if r["stopped"] == "memory" else _silent_fill(ws, spec)
        return _stop(ws, spec, record, "memory" if r["stopped"] == "memory" else "fill" if got else "quiet", why,
                     got.get("fill_points_mm") or [], log_lines, crossings=got.get("stop_crossings"),
                     **{k: (got.get("fill_place") or {}).get(k) for k in ("suspected", "found_by")})
    if why.startswith("hex core: "):
        return _stop(ws, spec, record, "join", why[len("hex core: "):], join_places(ws), log_lines)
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
                 suspected=(stage.get("fill_place") or {}).get("suspected"), found_by=(stage.get("fill_place") or {}).get("found_by"))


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
    if driven(spec):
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
    (the live fan, 22 Dec: 96% of its columns changed for a fix round the hub). None when they were not kept."""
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
    if not driven(spec) or spec.get("layer_route") != "A" or not fixes(spec, "layers") or fixes(spec, "columns"):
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
    skip = {DRIVEN, FIXES, RESUME, HX.SPEC_KEY, "regions"}
    h.update(json.dumps({k: v for k, v in spec.items() if k not in skip}, sort_keys=True, default=float).encode())
    return h.hexdigest()


def kept_stack(ws: Path, spec: dict):
    """(the columns as built before any fix, their record) of the build this one goes on from, None to build them. On
    the jet engine (b002_010, 363,270 columns) they took five of a stop's eight minutes, the same columns each time."""
    if not (driven(spec) and spec.get(RESUME)):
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
    if not driven(spec) or stack.meets:
        return
    try:
        np.savez(ws / STACK, key=_stack_key(ws, spec), rec=json.dumps(rec, default=float), stepped=stack.stepped,
                 **{k: v for k in STACK_ARRAYS if (v := getattr(stack, k)) is not None})
    except (OSError, TypeError, ValueError):
        logger.warning("bodyfit: the columns were not kept", exc_info=True)
        (ws / STACK).unlink(missing_ok=True)


# ------------------------------------------------------------------------------------------- a stop with no place named
def note_fill_surface(ws: Path, X: np.ndarray, T: np.ndarray, rec: dict) -> None:
    """The surface the fill is given (mm), written before it starts: a stop's place is looked for on it when the fill
    itself never came back to say one, and the pictures of the spot are drawn from it."""
    try:
        used, inv = np.unique(np.asarray(T, np.int64), return_inverse=True)
        np.savez(ws / FILL_SURFACE, X=np.asarray(X, float)[used], T=inv.reshape(-1, 3))
    except (OSError, ValueError, IndexError) as exc:
        rec["fill_surface_why"] = f"{type(exc).__name__}: {str(exc)[:120]}"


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


def tightest(X: np.ndarray, T: np.ndarray, most: int = 8) -> list[list[float]]:
    """Where a closed surface leaves a filler the least room (mm, the worst first): two sheets of it closest for the
    size of their own triangles, a fold at an edge, a triangle with no height. The filler named nothing: a place to
    look, not a proof."""
    from scipy.spatial import cKDTree
    X, T = np.asarray(X, float), np.asarray(T, np.int64)
    P = X[T]
    N = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
    area = np.linalg.norm(N, axis=1)
    L = np.linalg.norm(P - np.roll(P, -1, axis=1), axis=2)
    size = np.maximum(L.mean(axis=1), 1e-300)
    N = N * _into_the_fluid(X, T, N)[:, None]
    n = N / np.maximum(area, 1e-300)[:, None]
    # a triangle with no height: its height over its longest side (0.87 for an even one)
    score = np.minimum(1.0, area / np.maximum(L.max(axis=1) ** 2, 1e-300) / 0.87)
    # a crease: the room left between the two triangles of an edge, as the share of a half turn (a sharp edge standing
    # into the fluid leaves plenty)
    E = np.sort(np.concatenate([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]]), axis=1)
    who = np.tile(np.arange(len(T)), 3)
    o = np.lexsort((E[:, 1], E[:, 0]))
    E, who = E[o], who[o]
    two = np.flatnonzero((E[:-1] == E[1:]).all(axis=1))
    a, b = who[two], who[two + 1]
    mid = P.mean(axis=1)
    open_ = 1.0 - np.arccos(np.clip((n[a] * n[b]).sum(axis=1), -1.0, 1.0)) / np.pi
    open_[((mid[b] - mid[a]) * n[a]).sum(axis=1) <= 0] = 1.0
    for t in (a, b):
        np.minimum.at(score, t, open_)
    # two sheets close to each other: the nearest triangle that shares no corner and faces the other way
    k = min(24, len(T))
    d, j = cKDTree(mid).query(mid, k=k)
    d, j = d.reshape(len(T), k), j.reshape(len(T), k)
    shares = np.zeros_like(j, dtype=bool)
    for c in range(3):
        shares |= (T[j] == T[:, c][:, None, None]).any(axis=2)
    against = (n[j] * n[:, None, :]).sum(axis=2) < -0.2
    gap = ((mid[j] - mid[:, None, :]) * n[:, None, :]).sum(axis=2) / size[:, None]
    near = ~shares & against & (d <= 2.0 * size[:, None]) & (gap > 0)
    score = np.minimum(score, np.where(near, gap, 1.0).min(axis=1))
    out: list[int] = []
    for i in np.argsort(score, kind="stable")[:2000]:
        if all(np.linalg.norm(mid[i] - mid[q]) > 4.0 * size[i] for q in out):
            out.append(int(i))
        if len(out) >= most:
            break
    return mid[out].tolist()


def name_a_place(ws: Path, spec: dict, rec: dict, X: np.ndarray, T: np.ndarray) -> None:
    """A stop never goes to the engineer without a place: where gmsh and the looks for a fold or a crossing named none,
    the crossings of the whole surface it was given (the cubes' join with the layer top), else its tightest places."""
    note_fill_surface(ws, X, T, rec)
    if not driven(spec) or rec.get("fill_points_mm") or not len(T):
        return
    from meshpipeline.engines.bodyfit import bodyfit_mesh as BM
    pts, by = [], "the cubes' join crossing the layer top"
    try:
        pts = BM.crossing_spots(X, T, rec)
        if not pts:
            pts, by = tightest(X, T), SUSPECT
    except Exception as exc:  # noqa: BLE001 - a look that fails is said; the stop stands
        rec["tightest_why"] = f"{type(exc).__name__}: {str(exc)[:160]}"
    if pts:
        rec["fill_points_mm"] = [[round(float(v), 6) for v in p] for p in pts]
        rec["fill_place"] = {"found_by": by, "points": len(pts), "suspected": by == SUSPECT}


def _silent_fill(ws: Path, spec: dict) -> dict:
    """Where a fill that was stopped for its silence most likely stood: the places name_a_place finds on the surface it
    was given (written as it started). {} when the step had not come to the fill yet."""
    try:
        with np.load(ws / FILL_SURFACE) as z:
            X, T = z["X"], z["T"]
    except (OSError, ValueError, KeyError):
        return {}
    rec: dict = {"fill": True}
    name_a_place(ws, spec, rec, X, T)
    return rec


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


def _stop(ws: Path, spec: dict, record: dict, kind: str, why: str, pts: Any, log_lines: list, **more: Any) -> None:
    pts = [[round(float(x), 4) for x in p] for p in np.asarray(pts, dtype=float).reshape(-1, 3)] if len(pts) else []
    share = _heights_at(ws, pts, float(spec.get("wall_m") or 0.0) * MM)
    unknown = ("this part is built with no layers" if int(spec.get("layers") or 0) <= 0 else
               "it stopped before the layers were grown" if kind == "cubes" else "their heights were not kept") \
        if pts and not share else ""
    record["spot"] = {"kind": kind, "why": why, "count": len(pts), "at_mm": pts, "kept": _on_hand(ws, record),
                      "layer_share": share, "layer_share_unknown": unknown, "filled_with": record.get("filler_ran") or "",
                      **({"grown_by": "gmsh"} if grown_whole(spec) else {}),
                      **{k: v for k, v in more.items() if v}}
    log_lines.append(f"[bodyfit] stopped at the {kind}: {why}")


def _on_hand(ws: Path, record: dict) -> list[str]:
    return ["wall"] + (["cubes"] if (record.get("hexcore") or {}).get("ok") and (ws / HX.JOIN_FILE).is_file() else [])


def _grown_broken(ws: Path) -> None:
    (ws / KEPT).write_text(json.dumps({**_kept(ws), GROWN_BROKEN: True}, default=float))


def _broken_cells(ws: Path, spec: dict, record: dict, r: dict, log_lines: list) -> None:
    """A mesh was made and some of its cells are broken: where checkMesh put them, in the layers or in the fill."""
    from meshpipeline.engines.bodyfit.bad_cells import bad_places
    try:
        places, counts = bad_places(ws, most=None, broken=True)
    except (OSError, ValueError):
        places, counts = np.zeros((0, 3)), {}
    inside: dict[str, int] = {}
    if len(places):
        try:
            tris = HB.read_binary_stl(ws / "bodyfit_surface.stl") / MM       # (inside with no cubes: not written)
            stack = HB._fill_stack(ws, spec, places)
            fill = np.asarray(HX.in_fill(HB.WallDistance(tris)(places), stack), dtype=bool)
            inside = {"in_the_layers": int((~fill).sum()), "in_the_fill": int(fill.sum())}
        except (OSError, ValueError):
            inside = {}
    if r.get("route") in ("A", "A2") and inside.get("in_the_layers"):
        _grown_broken(ws)
    return _stop(ws, spec, record, "cells", "the mesh has " + ", ".join(map(str, r.get("fatal") or [])), places * MM,
                 log_lines, checks={k: v for k, v in counts.items() if v}, **inside)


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


__all__ = ["DRIVEN", "FACES", "FILLS", "FILL_SURFACE", "FIXES", "KEPT", "RESUME", "COLUMNS_BEFORE", "aims", "as_extruded", "driven", "filler",
           "filler_name", "fixes", "grown_by_gmsh", "grown_whole", "heights_asked", "inside", "join_places", "keep_stack", "kept_stack", "kept_wall",
           "kept_wrap", "least_height", "name_a_place", "note_columns", "note_heights", "note_tops", "on_faces", "reach",
           "read_columns", "run", "shape", "tightest", "wall_nodes"]
