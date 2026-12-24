# Responsibility: A BAD SPOT ON A FINISHED MESH (the pipeline's step 9): the mesh that stands as a stop is told (contracts/
#   fix_spot), so that every tool of its route and Opus's own script work there as they do where a build stopped, and only
#   those places change.
# Owns: which of its cells are bad (every one past a limit, as measured), what can be done to them on each kind of mesh, and
#   an answer as the rework it is.
# Boundaries: the rework itself is its route's (routes/hexcore.rework_build and local_rework for a flow mesh, routes/gmsh_fea
#   for a solid one, routes/sheet_fea for a sheet). What a route can change in place it says itself (its `in_place`).
# Collaborates with: engineer/session.py (_t_fix_spot, and a build's fix_there), engineer/routes (in_place), engines/spot_cells.
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import numpy as np

from meshpipeline.contracts.fix_spot import Way
from meshpipeline.engineer import picture_set as PS

STAGE = "the finished mesh"
#: each way's region tool (controls.REWORK_TOOLS), in the order they are told
TOOLS = {"size": "remesh_size", "improve": "improve_quality", "move": "move_nodes", "even": "smooth_sizes",
         "through": "n_through_wall", "band": "edge_band", "new_layers": "layers", "script": "script"}
#: where a rework goes when no place is named: every cell the measure found past a limit
BAD = {"bad": True}
PLACE = ("at_mm", "reach_mm", "where", "faces")
#: places of bad cells told one by one, the largest first; the rest as one number
TOLD = 24


def places(arrays: Any) -> list[dict[str, Any]]:
    """Every bad cell of a mesh (its facts' arrays), as a place its own size round it."""
    if "BC" not in arrays:
        return []
    return [{"point": [round(float(x), 5) for x in p], "radius_mm": float(f"{float(h):.5g}")}
            for p, h in zip(arrays["BC"], arrays["BH"], strict=True)]


def groups(arrays: Any, worst: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The bad cells as the places they make, the largest first: cells within three of their sizes of each other are one
    place (picture_set.cluster's measure). Each with how many, the parts they lie in, a bad cell near its middle, its box, the
    sizes and the worst value there, and what of the CAD the listed worst ones touch."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    from scipy.spatial import cKDTree
    if "BC" not in arrays or not len(arrays["BC"]):
        return []
    C, H = np.asarray(arrays["BC"], float), np.asarray(arrays["BH"], float)
    n = len(C)
    far, to = cKDTree(C).query(C, k=min(n, 16))
    far, to = far.reshape(n, -1), to.reshape(n, -1)
    a = np.repeat(np.arange(n), far.shape[1])
    b = to.ravel()
    on = far.ravel() <= 3.0 * np.maximum(H[a], H[b])
    _n, own_ = connected_components(coo_matrix((np.ones(int(on.sum())), (a[on], b[on])), shape=(n, n)), directed=False)
    order = np.argsort(own_, kind="stable")
    out = []
    for rows in np.split(order, np.flatnonzero(np.diff(own_[order])) + 1):
        X, h = C[rows], H[rows]
        low, high = X.min(axis=0) - h.max() / 2, X.max(axis=0) + h.max() / 2
        near = X[int(np.argmin(np.linalg.norm(X - X.mean(axis=0), axis=1)))]
        said = [w for w in worst if w.get("at_mm") and (low <= np.asarray(w["at_mm"], float)).all() and (np.asarray(w["at_mm"], float) <= high).all()]
        out.append({
            "cells": len(rows), **({"in": by_part(arrays, rows)} if "BP" in arrays else {}), "at_mm": [_n4(x) for x in near], "box_mm": [_n4(x) for x in (*low, *high)],
            "size_mm": [_n4(h.min()), _n4(h.max())],
            **{f"worst_{k[3:]}": _n4((np.min if k == "BQ_shape" else np.max)(np.asarray(arrays[k])[rows])) for k in arrays if k.startswith("BQ_")},
            **({"touches": sorted({t for w in said for t in w.get("touches") or []})} if any(w.get("touches") for w in said) else {})})
    return sorted(out, key=lambda g: -int(g["cells"]))


def by_part(arrays: Any, rows: Any = None) -> dict[str, int]:
    """How many of the bad cells (all, or those `rows`) lie in each part, the most first; {} for a mesh of one fluid."""
    if "BP" not in arrays:
        return {}
    its = np.asarray(arrays["BP"])
    part, n = np.unique(its if rows is None else its[rows], return_counts=True)
    return {f"P{int(part[i])}": int(n[i]) for i in np.argsort(-n, kind="stable")}


def counted(run_dir: Path, bid: str, worst: list[dict[str, Any]]) -> dict[str, Any]:
    """Every bad cell of a build, not only the listed ones: the places they make (`groups`) and how many each part has
    (`by_part`: a hinge's 30 listed rows lay in one small body, and Opus wrote that all 321 did). {} when its cells were
    not kept."""
    try:
        with np.load(run_dir / "builds" / bid / "mesh_facts.npz") as z:
            a = {k: z[k] for k in z.files if k in ("BC", "BH", "BP") or k.startswith("BQ_")}
    except (OSError, ValueError, KeyError):
        return {}
    return {**({"groups": got} if (got := groups(a, worst)) else {}), **({"by_part": n} if (n := by_part(a)) else {})}


def lie_in(raw: dict[str, Any]) -> dict[str, Any]:
    """`counted` as Opus reads it: the largest places one by one, the rest as one number."""
    at = raw.get("groups") or []
    return {**({"they_lie_in": at[:TOLD]} if at else {}),
            **({"and": f"{len(at) - TOLD:,} smaller places with {sum(int(g['cells']) for g in at[TOLD:]):,} of them"} if len(at) > TOLD else {}),
            **({"by_part": raw["by_part"]} if raw.get("by_part") else {})}


def _n4(x: Any) -> float:
    return float(f"{float(x):.4g}")


def not_whole(path: str) -> str:
    """Why the mesh a finished build names cannot be read back ("" when it is all there): each of its files is there, holds
    something and has its own end."""
    p = Path(path)
    flow = p.name == "polyMesh"
    for name in ("points", "faces", "owner", "neighbour", "boundary") if flow else ("",):
        f = p / name if name else p
        f = f if f.exists() or not name else f.with_name(name + ".gz")
        if not f.is_file():
            return f"its mesh file {name or p.name} is not there"
        size = f.stat().st_size
        if not size:
            return f"its mesh file {f.name} is empty"
        with f.open("rb") as fh:
            fh.seek(max(0, size - 4096))
            end = fh.read()
        if (flow and f.suffix != ".gz" and b")" not in end) or (f.suffix == ".msh" and b"$End" not in end):
            return f"its mesh file {f.name} stops before its end ({size:,} bytes)"
    return ""


def stop(route: Any, run_dir: Path, bid: str) -> tuple[Any, dict[str, Any]] | None:
    """(the code its ways come from, the mesh of build `bid` as a stop): how many of its cells are bad, and what its route can
    change in place. A mesh that cannot be is told as the last step before it (`instead`), with why. None when the route
    says nothing of it."""
    here = getattr(route, "in_place", lambda _d, _b: None)(run_dir, bid)
    if here is None:
        return None
    try:
        facts = json.loads((run_dir / "builds" / bid / "mesh_facts.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    bad = facts.get("bad_elements") or {}
    raw: dict[str, Any] = {"count": int(bad.get("bad_cells") or bad.get("under_floor") or 0), "go_on_from": bid}
    if raw["count"] and (sizes := [float(w["size_mm"]) for w in (bad.get("worst") or [])[:raw["count"]] if w.get("size_mm")]):
        raw["reach_mm"] = float(f"{PS.reach_of(max(sizes)):.3g}")
    if raw["count"]:
        raw.update(counted(run_dir, bid, bad.get("worst") or []))   # (measured before the cells were kept: one number)
    if here.get("instead"):
        step_code, was = here["instead"]
        return step_code, {**was, **raw}
    return sys.modules[__name__], {"stage": STAGE, "kind": "finished", **raw, "in_place": here}


def not_done(raw: dict[str, Any], fix: dict[str, Any], why: str) -> dict[str, Any]:
    """The same mesh as a stop after a fix on it broke, hung or did not fit: where it was to go, and why it did not."""
    where = fix.get("where") or {}
    got = where.get("places") or [w for w in ({k: where[k] for k in ("box", "point", "radius_mm") if k in where},) if w]
    middle = [p["point"] if p.get("point") else [(float(p["box"][i]) + float(p["box"][i + 3])) / 2 for i in range(3)] for p in got]
    return {**raw, "why": why, "at_mm": middle, "faces": list(where.get("faces") or []), "places": got}


def step(raw: dict[str, Any]) -> str:
    return STAGE


#: what a script reads and leaves at a spot of a mesh of cells (sandbox/picture_child._cells_run)
_ROOM = ("the cells round the places are open: NODES (mm), CELLS (each the list of its faces, a face its nodes seen from "
         "outside), SPOT (cells: those at the places; {spot}), WALL [({wall}, cell, face)], FIXED: nodes that must stay, PART: "
         "the CAD file (times PART_TO_MM), np, gmsh, CORES. on_part(points) gives (the nearest places on the part, how far), mm. "
         "around(cells) gives the faces round them, fill(faces, size_mm) the "
         "(new nodes, tetrahedra) gmsh fills them with. Leave GONE, the cells you take out, and NEW, the ones you put in{new}; "
         "add rows to NODES, move those that are not FIXED. The new cells must fill the same room and meet the kept ones face to "
         "face. Example: more, tets = fill(around(SPOT['cells'])); NODES, GONE, NEW = np.vstack([NODES, more]), SPOT['cells'], tets")
SCRIPTS = {
    "flow": _ROOM.format(spot="non_ortho, skewness, volume_mm3 of each", wall="patch",
                         new=" (4, 5, 6 or 8 nodes in gmsh's order, or a list of faces)"),
    "solid": _ROOM.format(spot="shape, volume_mm3 of each", wall="CAD face", new=" (4 nodes each)"),
    # (sandbox/picture_child._elements_run)
    "sheet": ("the sheet's elements are open: NODES (mm), ELEMENTS (the 3 or 4 nodes of each, turned one way), SPOT (elements: those at "
              "the places; the smallest and largest angles_deg and past_a_limit of each), PART: the CAD file of the middle of the wall "
              "(mm), open in gmsh, np, CORES. around(elements) gives the closed rows of nodes round them, fill(rows, size_mm, "
              "quads=True) the (new nodes, elements) gmsh fills them with on the part, on_part(points) the part's nearest points. Leave "
              "GONE, the elements you take out, and NEW, the ones you put in (3 or 4 nodes each); add rows to NODES, or move them. The "
              "new elements must cover the same area and meet the kept ones edge to edge. Example: more, new = "
              "fill(around(SPOT['elements'])); NODES, GONE, NEW = np.vstack([NODES, more]), SPOT['elements'], new")}
#: what fills a hole in a flow mesh with tetrahedra, whichever way made the hole (engines/bodyfit/local_rework.TAKES)
_FILL = ("more.filler: delaunay (left out: this) or hxt, gmsh's two; more.grading: how much the fill's size may change from one cell "
         "to the next (left out: 0.25). Made once, as given; the first thing that fails is told with its places")
_SAYS: dict[str, dict[str, Way]] = {
    "flow": {
        "size": Way("cut out and filled again at it, or at more.factor times what is there; the wall layers there stay. Finer: the "
                    "hexahedra there cut into eight, or with more.cells fill everything there but the layers taken out and filled with "
                    "tetrahedra; more.band, where they are cut: fill (left out: this) takes the cells between them and the layers out "
                    "and fills them again to meet the finer ones, keep leaves them as they are. " + _FILL,
                    needs=("size_mm|factor",), more=("factor", "cells", "band", "filler", "grading")),
        "improve": Way("better shapes there at the size it has: the points moved, nothing reconnected; with more.refill true the cells "
                       "round its steep faces cut out and filled again instead. " + _FILL, more=("refill", "filler", "grading")),
        "new_layers": Way("the wall layers there grown again: count, more.first_mm, more.growth, one left out keeps what is there; "
                          "eased into the stacks round them. more.height: the share of that stack's height, over 0 to 1 (left out: "
                          "1). more.room, the cells over the layers that are filled again: band (left out: this) those that are "
                          "neither layer nor hexahedron, ring the hexahedra touching them too, reach every hexahedron within the "
                          "new layers' reach. " + _FILL,
                          needs=("count|first_mm|growth|height",), more=("first_mm", "growth", "height", "room", "filler", "grading"))},
    "solid": {
        "size": Way("cut out and filled again at it, or at more.factor times what is there", needs=("size_mm|factor",),
                    more=("factor",)),
        "improve": Way("better shapes there at the size it has"),
        "move": Way("nodes moved, nothing reconnected: for shape, or with more.sizes true for sizes more alike", more=("sizes",)),
        "even": Way("sizes graded smoothly from the mesh round it"),
        "through": Way("count elements through the wall there", needs=("count",)),
        "band": Way("bands along the edge there: count, or size_mm at the edge; more.whole_edge", needs=("count|size_mm",),
                    more=("whole_edge",))},
    "sheet": {
        "size": Way("meshed again there at it, or at more.factor times what is there", needs=("size_mm|factor",), more=("factor",)),
        "improve": Way("better shapes there at the size it has")}}


#: the kinds of mesh a script can also make whole again (more.whole), and the step whose script that is
WHOLE = {"sheet": "sheet_spot"}


def _whole(kind: str) -> Any:
    """The step whose script makes the whole mesh of this kind."""
    from importlib import import_module
    return import_module(f"meshpipeline.engineer.{WHOLE[kind]}")


def ways(raw: dict[str, Any]) -> dict[str, Way]:
    """Everything that can be done to the finished mesh, by contracts/fix_spot's names. Left without a place, a way goes to
    every bad cell; a mesh with none needs one."""
    here = raw["in_place"]
    kind, cannot = str(here["kind"]), dict(here.get("cannot") or {})
    known = int(raw.get("count") or 0) > 0
    out = {}
    for name, w in {**_SAYS[kind], "script": Way(SCRIPTS.get(kind, ""), needs=("code",))}.items():
        out[name] = Way(w.says, needs=(*w.needs, *(() if known else ("at_mm|where|faces",))), takes=(*w.takes, *PLACE), more=w.more,
                        cannot=str(cannot.get(name) or cannot.get("all") or ""))
    if kind in WHOLE:
        w, new = out["script"], _whole(kind).ways({"stage": STAGE})["script"]
        # (a mesh that cannot be opened at one place can still be made whole)
        out["script"] = Way(
            (f"in place it cannot run here: {w.cannot}. With" if w.cannot else f"{w.says}. Or, with") + f" more.whole true and no place, {new.says}",
            needs=("code", "whole") if w.cannot else (*w.needs[:1], *(f"{n}|whole" for n in w.needs[1:])), takes=w.takes, more=("whole",))
    return out


def _where(a: dict[str, Any], reach: Any) -> dict[str, Any]:
    """Where an answer goes, as a rework takes it: faces, one box or point, or several."""
    if a.get("faces"):
        return {"faces": list(a["faces"])}
    got = [*({"point": list(p), "radius_mm": reach} for p in a.get("at_mm") or []),
           *(dict(w) for w in a.get("where") or [])]
    return dict(BAD) if not got else got[0] if len(got) == 1 else {"places": got}


def own(a: dict[str, Any], raw: dict[str, Any]) -> dict[str, Any]:
    """Opus's answer as the rework of the build it is for."""
    how, more = str(a["how"]), dict(a.get("more") or {})
    if a.get("faces") and (a.get("at_mm") or a.get("where")):
        raise ValueError("faces, or places (at_mm, where), not both: a rework goes to one kind")
    if a.get("at_mm") and not (a.get("reach_mm") or raw.get("reach_mm")):
        raise ValueError("at_mm: no cell of this mesh is bad, so nothing says how far round each place to go: give reach_mm")
    if a.get("reach_mm") and not (a.get("at_mm") or a.get("faces")):
        raise ValueError("reach_mm goes with at_mm or faces: a place in where has its own radius_mm")
    if more.pop("whole", None):
        if any(a.get(k) for k in ("at_mm", "where", "faces")):
            raise ValueError("whole makes all of it again: it goes to no place")
        # (whole stays on the command: contracts/fix_spot.lost refuses an answer whose command says less than it did)
        return {**_whole(str(raw["in_place"]["kind"])).own({k: v for k, v in a.items() if k != "more"}, raw), "whole": True}
    args = {**more, **{k: a[k] for k in ("size_mm", "code") if a.get(k) is not None},
            **({"n": int(a["count"])} if a.get("count") is not None else {}),
            **({"reach_mm": a["reach_mm"]} if a.get("reach_mm") and a.get("faces") else {})}
    return {"op": "rework", "tool": TOOLS[how], "where": _where(a, a.get("reach_mm") or raw.get("reach_mm")), **({"args": args} if args else {})}


def told(code: Any, raw: dict[str, Any]) -> dict[str, Any]:
    """What a finished build says of it: how many cells are bad and the ways, for its spots."""
    from meshpipeline.contracts.fix_spot import _ways_told
    n = int(raw.get("count") or 0)
    return {"step": STAGE, "bad_cells": n, "places": "left out: at every one of them" if n else "give them",
            **lie_in(raw),
            **({"reach_mm": f"left out: {raw['reach_mm']}"} if raw.get("reach_mm") else {}),
            **({"instead": raw["why"]} if raw.get("why") else {}), **_ways_told(code.ways(raw))}


__all__ = ["BAD", "STAGE", "TOOLS", "by_part", "counted", "groups", "lie_in", "not_done", "not_whole", "own", "places", "step", "stop", "told", "ways"]
