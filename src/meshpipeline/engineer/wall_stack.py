# Responsibility: THE WALL LAYERS A PLAN COMES TO, IN NUMBERS, BEFORE ANYTHING IS BUILT: each stack's count, growth, first
#   layer and height, and the wall cell they stand on, every number with who set it - asked in a command, or the mesher's
#   own. (22 Dec, a propeller's card said "15 layers growing 1.25" and nobody saw the 48 mm they came to.)
# Boundaries: pure and quick: no file, no measuring, no mesh. A number worked out here is worked out by the code the build
#   works it out with; one a mesher only finds while it builds is None, with its rule in words. Nothing is judged.
# Collaborates with: engineer/routes (each mesher's own layers and wall cell, on its route's class: the functions the builds use),
#   application/card_part.py (the card's rows), the facts Opus reads before Proceed.
from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from meshpipeline.engineer.routes import cfd_route

ASKED, OWN = "asked", "mesher"


def _whole(where: Any, parts: set[str]) -> bool:
    ids = {w for w in where or ["all"] if isinstance(w, str)}
    return "all" in ids or (bool(parts) and ids >= parts)


def _wall_cell(route: Any, inside: bool, controls: list[dict[str, Any]], parts: set[str], **part: float | None) -> tuple[float | None, str, bool]:
    """(the wall cell in mm or None, who set it, whether the build is sure to take it)."""
    last = next((c for c in reversed(controls) if c.get("op") == "count_target" or (
        c.get("op") == "size" and c.get("size_mm") and _whole(c.get("where"), parts))), None)
    if last is not None and last["op"] == "size":
        return float(last["size_mm"]), ASKED, True
    if last is not None:
        return None, "the count asked", False                 # (the cell that count comes to)
    cell, sure = route.own_wall_mm(inside=inside, **part)
    return cell, OWN, sure


def layers_fit_the_passage(mesher: str) -> bool:
    """Whether this mesher's own stack in a passage is what the passage has room for, measured all along it by the build."""
    return bool(cfd_route(mesher).layers_fit_the_passage)


def fits_the_last_layer(mesher: str) -> bool:
    """Whether this mesher's build works the last layer out against the first cell outside it (routes/layer_fit)."""
    return bool(cfd_route(mesher).fits_the_last_layer)


def own_stacks(mesher: str, *, inside: bool, controls: list[dict[str, Any]] | None = None, parts: Iterable[str] = (),
               extent_mm: float | None = None, width_mm: float | None = None, bore_mm: float | None = None) -> dict[str, Any]:
    """What the plan's layers come to on this mesher: {"wall_mm", "wall_by", "wall_sure", "stacks", "rule"}, a stack each
    for the layers commands in force ({} of them: the mesher's own): {"id", "where", "count", "growth", "first_mm",
    "total_mm", "last_mm", "by": who set each}; and on a mesher that lays each command on its own faces, the wall no
    command names, as `rest`. `parts`: the part ids that together are the whole; `extent_mm`: its
    largest side; `width_mm`: its narrowest width (bodyfit/staging.narrowest_width); `bore_mm`: the narrowest inlet's
    diameter. A number not known before the build is None; `wall_sure` False: the build may take another wall cell."""
    from meshpipeline.engineer.controls import latest
    from meshpipeline.engines.bodyfit.plan import stack_height
    route = cfd_route(mesher)
    ids, commands = {str(p) for p in parts}, latest(controls or [])
    wall, by, sure = _wall_cell(route, inside, commands, ids, extent_mm=extent_mm, width_mm=width_mm, bore_mm=bore_mm)
    stacks = []
    asks = [c for c in commands if c.get("op") == "layers"]
    # (the hex core round a body: the wall no layers command names has none - routes/hexcore._layer_groups)
    rest = [{"op": "layers", "count": 0, "rest": True}] if route.layers_by_face and not inside and asks and not any(
        _whole(c.get("where"), ids) for c in asks) else []
    for c in [*asks, *rest] or [{}]:
        n, g, first = route.own_layers(c, inside=inside, wall_mm=wall, bore_mm=bore_mm)
        height = last = None
        if first is not None and g is not None and n > 0:
            height, last = stack_height(first, g, n), first * g ** (n - 1)
        asked = {k: bool(c.get(f)) for k, f in (("growth", "growth"), ("first_mm", "first_mm"), ("total_mm", "total_mm"))}
        stacks.append({
            "id": c.get("id"), "where": list(c.get("where") or ["all"]), "count": n, "growth": g, "first_mm": first,
            "total_mm": height if height is not None else float(c["total_mm"]) if c.get("total_mm") else None, "last_mm": last,
            **({"rest": True} if c.get("rest") else {}),
            "by": {"count": ASKED if c.get("count") is not None and not c.get("rest") else OWN, **{k: ASKED if v else OWN for k, v in asked.items()}}})
    return {"wall_mm": wall, "wall_by": by, "wall_sure": sure, "stacks": stacks, "rule": route.layer_rule}


__all__ = ["ASKED", "OWN", "fits_the_last_layer", "layers_fit_the_passage", "own_stacks"]
