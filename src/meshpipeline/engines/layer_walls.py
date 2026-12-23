# Responsibility: Every wall of a flow mesh by the layers that stand on it: the share of its area with every layer asked,
#                 with fewer and with none, and the places with fewer or none - the part's wall, and every other wall in
#                 the mesh (the ground it stands on). One record, the same for every mesher.
# Boundaries: arranges what engines/layer_census counted; it counts nothing itself and judges nothing.
# Collaborates with: engines/layer_census (the count), every flow engine's finalize and engineer/routes/foam_cfd.py (the
#                    mesh's quality record), engineer/routes/built_sizes.py (what Opus reads),
#                    contracts/narration.layer_cover_words (the page's words).
"""EACH WALL'S LAYERS, TOLD ONCE. The three shares of a wall add up to all of it, so no two figures can say two things of
one wall. A part's facts said "100% of the wall has a layer" beside a lower share with every layer, and never
that the ground under it had none; Opus told the user every part of the wall has a layer. Some had none, where the
part meets the ground."""
from __future__ import annotations

import json
import logging
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)

#: the places told of a wall with fewer layers or none, the largest first
MOST_PLACES = 3
#: a mesh's quality record keeps {wall: of()} under this
KEY = "layer_walls"
#: a part whose wall is several patches, as one wall
PART = "the part"
#: the patches of a mesh that are walls, by their type
WALLS = ("wall", "mappedwall")
#: what every OpenFOAM engine calls its mesh
POLYMESH = "constant/polyMesh"
#: beside the case, the count on each face of the part's wall (by_face)
FACES_FILE = "wall_layers.npz"


def of(per: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """Each wall the census counted: {name: {area_m2, asked_everywhere shares in percent of its area: every_pct, fewer_pct,
    none_pct (runs_out_pct of it where a stack beside it runs out to nothing, the rest bare), and fewer_at / none_at:
    [{at_m, wall_pct, layers: [fewest, most]}]}}."""
    out = {}
    for name, v in (per or {}).items():
        if not isinstance(v, Mapping) or v.get("area_without_layers") is None:
            continue
        out[str(name)] = {
            "area_m2": float(v.get("area_m2") or 0.0),
            **{k: round(100.0 * float(v[f]), 2) for k, f in (("every_pct", "area_with_full_layers"),
                                                             ("fewer_pct", "area_with_fewer_layers"),
                                                             ("none_pct", "area_without_layers"),
                                                             ("runs_out_pct", "area_run_out"))},
            **{k: [{"at_m": list(p["at_m"]), "wall_pct": round(100.0 * float(p["area_share"]), 2), "layers": list(p["layers"])}
                   for p in (v.get(k) or [])[:MOST_PLACES]] for k in ("fewer_at", "none_at")}}
    return out


def together(walls: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Several walls as one, by their areas."""
    rows = [w for w in walls if w]
    area = sum(float(w["area_m2"]) for w in rows)
    if len(rows) < 2 or area <= 0:
        return dict(rows[0]) if rows else {}
    part = [float(w["area_m2"]) / area for w in rows]
    out: dict[str, Any] = {"area_m2": area, **{k: round(sum(s * float(w[k]) for s, w in zip(part, rows, strict=True)), 2)
                                               for k in ("every_pct", "fewer_pct", "none_pct", "runs_out_pct")}}
    for k in ("fewer_at", "none_at"):
        places = [{**p, "wall_pct": round(s * float(p["wall_pct"]), 2)} for s, w in zip(part, rows, strict=True) for p in w[k]]
        out[k] = sorted(places, key=lambda p: -p["wall_pct"])[:MOST_PLACES]
    return out


def shares(per: Mapping[str, Any], asked: int) -> dict[str, float]:
    """The part's wall in the quality record's own keys, by area: the layers there of the layers asked, the mean count,
    the share with every layer and the share with any."""
    rows = [v for v in per.values() if float(v.get("area_m2") or 0.0) > 0.0]
    area = sum(float(v["area_m2"]) for v in rows)
    if not rows or asked <= 0:
        return {}
    by = lambda key: sum(float(v[key]) * float(v["area_m2"]) for v in rows) / area      # noqa: E731
    return {"layer_coverage_pct": round(100.0 * by("mean_layers") / asked, 2), "layers_mean": round(by("mean_layers"), 3),
            "layer_area_full_pct": round(100.0 * by("area_with_full_layers"), 2),
            "layer_area_any_pct": round(100.0 * (1.0 - by("area_without_layers")), 2)}


def record(meshes: Mapping[Path, list[str]], asked: int, *, first_m: float | None = None, growth: float | None = None,
           plain_cell_m: float | None = None, wall_cell_m: float | None = None, visc_m: float | None = None) -> dict[str, Any]:
    """THE LAYERS OF A BUILT FLOW MESH against the `asked`, as its quality record holds them, whichever mesher made it:
    `meshes` names the part's walls in each polyMesh (one, or one a region). Counted once, by engines/layer_census: the
    part's shares, first layer, growth and stack; each of its walls (per_patch_layers); every wall of the mesh, the ground
    too, under KEY. {} with none asked; a mesh that cannot be walked says why."""
    from meshpipeline.engines.bodyfit.plan import stack_height
    from meshpipeline.engines.layer_census import built_layers, census, core_jump, height_quality, y_plus_figures
    if asked <= 0:
        return {}
    mine: dict[str, Any] = {}
    rest: dict[str, Any] = {}
    why = ""
    for mesh, walls in meshes.items():
        if not (mesh / "boundary").is_file():
            why = why or "no OpenFOAM mesh was written to count them on"
            continue
        beside = others(mesh, walls) if mesh.parent.name == "constant" else []     # (a region's other walls were given none)
        on: dict[str, Any] = {}
        per, said = census(mesh, asked, [*walls, *beside], planned_first_m=first_m, plain_cell_m=plain_cell_m,
                           wall_cell_m=wall_cell_m, visc_m=visc_m or None, beside=beside, per_face=on)
        if on and mesh.parent.name == "constant":
            np.savez_compressed(mesh.parents[1] / FACES_FILE, **{k: np.concatenate([on[w][k] for w in on]) for k in ("ids", "count", "area")})
        why = why or said
        for name, v in per.items():
            (rest if name in beside else mine)[name if name not in mine else f"{mesh.parent.name}/{name}"] = v
    if not mine:
        return {"layers_requested": asked, "layer_coverage_source": "unmeasured",
                "layer_census_note": why or "no wall of the part is in the mesh"}
    every = of(mine)
    planned = stack_height(first_m, growth, asked) if first_m and growth else None
    jump, plus = core_jump(mine), y_plus_figures(mine)
    return {
        "layers_requested": asked, "layer_coverage_source": "census", **height_quality(mine), **shares(mine, asked),
        KEY: {**({PART: together(every.values())} if len(every) > 1 else every), **of(rest)},
        "layer_built": built_layers(mine, asked, planned_stack_m=planned),
        # CFDREQ-910: the jump from the last layer to the cell over it, measured, with its warning when large
        **({"layer_to_core_jump": jump} if jump else {}),
        # LAD-cfd-tmp11: the first cell's y+ by wall area, where the plan knows the wall's viscous length
        **({"layer_y_plus": plus} if plus else {}),
        "per_patch_layers": {
            n: {"layers": v["mean_layers"], "target": asked, "coverage_pct": v["coverage_pct"],
                **{k: v.get(k) for k in ("area_with_full_layers", "area_with_any_layer", "layers_by_area", "first_layer_m",
                                         "stack_m", "growth", "first_cell_m", "area_at_plan")}} for n, v in mine.items()}}


def asked_of(case: Path) -> int:
    """How many layers the run asked for on the walls of the flow mesh in `case`, from what it recorded; 0 with nothing on
    record. (An engine that keeps its case in a folder of its own has its record in the one over it.)"""
    from meshpipeline.engines.cfd_exports import case_root
    from meshpipeline.engines.place_index_cfd import layers_asked
    over = [case.parent] if case_root(case.parent) == case else []
    for ws in (*over, case):
        try:
            q = json.loads((ws / "mesh_quality.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            q = None
        if n := layers_asked(q if isinstance(q, dict) else None, ws):
            return n
    return 0


def wall_faces(polymesh: Path) -> np.ndarray:
    """Every face of the walls in `polymesh`, the ground too."""
    from meshpipeline.engines.polymesh_surface import read_boundary_patches
    return np.concatenate([np.zeros(0, np.int64), *(np.arange(p["start_face"], p["start_face"] + p["n_faces"])
                                                    for p in read_boundary_patches(polymesh) if str(p["type"]).lower() in WALLS)])


def cells(polymesh: Path, mesh: Mapping[str, Any]) -> tuple[np.ndarray | None, str]:
    """(WHICH CELLS OF A FLOW MESH ARE ITS LAYERS, "") - one bool a cell, on every wall of `polymesh`, the ground too: the very
    cells the count is made of (layer_census.layer_cells), for a picture of the mesh - or (None, why) when the count cannot
    name them. `mesh` as cfd_cell_measures reads it."""
    from meshpipeline.engines import layer_census as LC
    pm = Path(polymesh)
    asked = asked_of(pm.parents[1] if pm.parent.name == "constant" else pm.parents[2])
    if not asked and not (pm / LC.LAYER_CELLS_FILE).is_file():
        return None, "no wall layers were asked for on this mesh"
    if why := LC.too_big_to_walk(int(mesh["n_cells"])):
        return None, why
    if not len(walls := wall_faces(pm)):
        return None, "the mesh has no wall"
    return LC.layer_cells(dict(mesh), walls, asked, pm), ""


def by_face(workspace: Path, walls: Sequence[str]) -> tuple[np.ndarray, np.ndarray] | None:
    """The layers counted on each mesh face of `walls` and its area, in the order the mesh's boundary holds those patches;
    None where one of them was not counted."""
    from meshpipeline.engines.bodyfit.polymesh_surface import read_boundary_patches
    ws = Path(workspace)
    try:
        with np.load(ws / FACES_FILE) as z:
            ids, count, area = z["ids"], z["count"], z["area"]
        want = [np.arange(p["start_face"], p["start_face"] + p["n_faces"]) for p in read_boundary_patches(ws / POLYMESH) if p["name"] in walls]
    except (OSError, ValueError, KeyError):
        return None
    faces = np.concatenate(want) if want else np.zeros(0, np.int64)
    row = np.argsort(ids)
    at = np.searchsorted(ids, faces, sorter=row)
    if not len(faces) or at.max(initial=0) >= len(ids) or not np.array_equal(ids[row[at]], faces):
        return None
    return count[row[at]], area[row[at]]


def of_case(workspace: Path, patches: Sequence[Mapping[str, Any]], *, asked: int = 0, first_m: float | None = None,
            growth: float | None = None) -> dict[str, Any]:
    """record() for a finished case, on the walls the run declared in `patches`, else the mesh's own - never the ground -
    against the layers it was `asked` for: those said here, else what the case itself was given (layer_census.
    requested_layers_for). {} when no layers were asked."""
    from meshpipeline.engines import layer_census as LC
    ws = Path(workspace)
    given, stated, written = LC.requested_layers_for(ws)
    if (asked or given) <= 0:
        return {}
    return {"layers_stated": stated or None, "layers_in_meshdict": written,
            **record({ws / POLYMESH: LC.body_walls_of(ws, list(patches or ()))}, asked or given,
                     first_m=first_m or LC.planned_first_of(ws), growth=growth or LC.planned_growth_of(ws),
                     plain_cell_m=LC.planned_plain_cell_of(ws), wall_cell_m=LC.plain_wall_cell_of(ws), visc_m=LC.wall_visc_of(ws))}


def _counted(q: Mapping[str, Any]) -> list[str]:
    return [k for k in q if k.startswith(("layer_", "layers_", "per_patch_layers"))]


def forget(q: dict[str, Any], workspace: Path) -> None:
    """A finished mesh changed in place: what was counted on it before is out of its record `q` and its case, to be counted
    again on the mesh as it is now."""
    for k in _counted(q):
        q.pop(k)
    (Path(workspace) / FACES_FILE).unlink(missing_ok=True)


def onto(q: dict[str, Any], workspace: Path, patches: Sequence[Mapping[str, Any]], **said: Any) -> None:
    """The layers of a finished case onto its quality record `q` (of_case, `said`: its keywords). A count already there
    stands, unless it was made against another number of layers than the user asked. Never raises: a mesh is delivered with
    its layers uncounted, and that is said."""
    from meshpipeline.engines.layer_census import requested_layers_for
    try:
        want = int(said.get("asked") or requested_layers_for(workspace)[1])
        if q.get(KEY) and want in (0, q.get("layers_requested")):
            return
        got = of_case(workspace, patches, **said)
        for k in _counted(q):
            q.pop(k)
        q.update(got)
    except Exception:  # noqa: BLE001 - evidence, not a verdict
        logger.exception("the layers were not counted")


def told(q: Mapping[str, Any]) -> dict[str, Any]:
    """The count as a build's facts carry it to the page: the layers there of those asked, and the wall's three shares."""
    full, some = q.get("layer_area_full_pct"), q.get("layer_area_any_pct")
    return {"layer_coverage_pct": q.get("layer_coverage_pct"),
            **({} if full is None or some is None else
               {"layer_shares": {"asked": q.get("layers_requested"), "every_pct": full, "fewer_pct": round(float(some) - float(full), 2),
                                 "none_pct": round(100.0 - float(some), 2)}})}


def others(polymesh: Path, walls: Iterable[str]) -> list[str]:
    """The mesh's walls that are not the part's: the ground it stands on."""
    from meshpipeline.engines.bodyfit.polymesh_surface import read_boundary_patches
    own = set(walls)
    return [str(p["name"]) for p in read_boundary_patches(Path(polymesh))
            if str(p.get("type") or "") == "wall" and str(p["name"]) not in own and p.get("n_faces")]


__all__ = ["FACES_FILE", "KEY", "MOST_PLACES", "PART", "POLYMESH", "by_face", "of", "of_case", "onto", "others", "record", "shares", "together", "told"]
