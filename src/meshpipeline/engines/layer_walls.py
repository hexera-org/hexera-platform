# Responsibility: Every wall of a flow mesh by the layers that stand on it: the share of its area with every layer asked,
#                 with fewer and with none, and the places with fewer or none - the part's wall, and every other wall in
#                 the mesh (the ground it stands on).
# Boundaries: arranges what engines/layer_census counted; it counts nothing itself and judges nothing.
# Collaborates with: engines/layer_census (the count), engines/bodyfit/runner.py and engineer/routes/foam_cfd.py (the mesh's
#                    record), engineer/routes/built_sizes.py (what Opus reads).
"""EACH WALL'S LAYERS, TOLD ONCE. The three shares of a wall add up to all of it, so no two figures can say two things of
one wall. Live, 22 Dec: a bracket's facts said "100% of the wall has a layer" beside "97.61% has every layer", and never
that the ground under it had none; Opus told the user every part of the wall has a layer. 2.39% had none, all of it where the
bracket meets the ground."""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

#: the places told of a wall with fewer layers or none, the largest first
MOST_PLACES = 3
#: a mesh's quality record keeps {wall: of()} under this
KEY = "layer_walls"
#: a part whose wall is several patches, as one wall
PART = "the part"


def of(per: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """Each wall the census counted: {name: {area_m2, asked_everywhere shares in percent of its area: every_pct, fewer_pct,
    none_pct, and fewer_at / none_at: [{at_m, wall_pct, layers: [fewest, most]}]}}."""
    out = {}
    for name, v in (per or {}).items():
        if not isinstance(v, Mapping) or v.get("area_without_layers") is None:
            continue
        out[str(name)] = {
            "area_m2": float(v.get("area_m2") or 0.0),
            **{k: round(100.0 * float(v[f]), 2) for k, f in (("every_pct", "area_with_full_layers"),
                                                             ("fewer_pct", "area_with_fewer_layers"),
                                                             ("none_pct", "area_without_layers"))},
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
                                               for k in ("every_pct", "fewer_pct", "none_pct")}}
    for k in ("fewer_at", "none_at"):
        places = [{**p, "wall_pct": round(s * float(p["wall_pct"]), 2)} for s, w in zip(part, rows, strict=True) for p in w[k]]
        out[k] = sorted(places, key=lambda p: -p["wall_pct"])[:MOST_PLACES]
    return out


def measure(case: Path, walls: list[str], asked: int, first_m: float | None = None, growth: float | None = None) -> dict[str, Any]:
    """The layers of a built flow mesh whose mesher keeps no count of its own cells (snappyHexMesh, cfMesh, Netgen), as its
    quality record holds them: each wall's shares, the first layer, the stack and the count as built, and the share of the
    layers asked that stand on the part's wall, by its area. {} where none were asked or the mesh cannot be walked."""
    from meshpipeline.engines.bodyfit.plan import stack_height
    from meshpipeline.engines.layer_census import built_layers, census, first_layer_quality
    mesh = Path(case) / "constant" / "polyMesh"
    if asked <= 0:
        return {}
    beside = others(mesh, walls)
    per, _why = census(mesh, asked, [*walls, *beside], planned_first_m=first_m, beside=beside)
    mine = {n: v for n, v in per.items() if n not in beside}
    own = list(mine.values())
    area = sum(float(v["area_m2"]) for v in own)
    if not own or area <= 0:
        return {}
    mean = sum(float(v["mean_layers"]) * float(v["area_m2"]) for v in own) / area
    every = of(per)
    if len(walls) > 1 and (part := together([every[n] for n in walls if n in every])):
        every = {PART: part, **{n: w for n, w in every.items() if n in beside}}
    planned = stack_height(first_m, growth, asked) if first_m and growth else None
    return {**first_layer_quality(mine), KEY: every, "layers_mean": round(mean, 3),
            "layer_built": built_layers(mine, asked, planned_stack_m=planned),
            "layer_coverage_pct": round(100.0 * mean / asked, 2)}


def others(polymesh: Path, walls: Iterable[str]) -> list[str]:
    """The mesh's walls that are not the part's: the ground it stands on."""
    from meshpipeline.engines.bodyfit.polymesh_surface import read_boundary_patches
    own = set(walls)
    return [str(p["name"]) for p in read_boundary_patches(Path(polymesh))
            if str(p.get("type") or "") == "wall" and str(p["name"]) not in own and p.get("n_faces")]


__all__ = ["KEY", "MOST_PLACES", "PART", "measure", "of", "others", "together"]
