# Responsibility: THE WALL LAYERS A PLAN COMES TO, IN NUMBERS, BEFORE ANYTHING IS BUILT: each stack's count, growth, first
#   layer and height, and the wall cell they stand on, every number with who set it - asked in a command, or the mesher's
#   own. (22 Dec, a propeller's card said "15 layers growing 1.25" and nobody saw the 48 mm they came to.)
# Boundaries: pure and quick: no file, no measuring, no mesh. A number worked out here is worked out by the code the build
#   works it out with; one a mesher only finds while it builds is None, with its rule in words. Nothing is judged.
# Collaborates with: engines/bodyfit/plan.py and engineer/routes (hexcore, foam_cfd: the same functions the builds use),
#   application/card_part.py (the card's rows), the facts Opus reads before Proceed.
from __future__ import annotations

from collections.abc import Iterable
from typing import Any

ASKED, OWN = "asked", "mesher"


def _whole(where: Any, parts: set[str]) -> bool:
    ids = {w for w in where or ["all"] if isinstance(w, str)}
    return "all" in ids or (bool(parts) and ids >= parts)


def _wall_cell(mesher: str, inside: bool, controls: list[dict[str, Any]], parts: set[str], extent_mm: float | None,
               width_mm: float | None, bore_mm: float | None) -> tuple[float | None, str, bool]:
    """(the wall cell in mm or None, who set it, whether the build is sure to take it)."""
    from meshpipeline.engines.bodyfit import plan as P
    from meshpipeline.engines.snappy import snappy_runner as SN
    last = next((c for c in reversed(controls) if c.get("op") == "count_target" or (
        c.get("op") == "size" and c.get("size_mm") and _whole(c.get("where"), parts))), None)
    if last is not None and last["op"] == "size":
        return float(last["size_mm"]), ASKED, True
    if last is not None:
        return None, "the count asked", False                 # (the cell that count comes to)
    if mesher == "bodyfit" and not inside and extent_mm:
        return 1e3 * P.wall_size(extent_mm * 1e-3, width_mm * 1e-3 if width_mm else None)[0], OWN, bool(width_mm)
    if mesher == "snappy" and inside and bore_mm:
        return bore_mm / SN.INTERNAL_CELLS_ACROSS / 2.0, OWN, True
    return None, OWN, False


def _found_by_the_build(mesher: str) -> tuple[int, float]:
    """(the layers with none asked, their growth) of a mesher whose build finds the heights itself."""
    if mesher == "netgen":
        from meshpipeline.engines.netgen import plan as N
        return N.DEFAULT_LAYERS, N.GROWTH
    if mesher == "vmtk":
        from meshpipeline.engines.vmtk import vmtk_runner as V
        return int(V._DEFAULTS["boundary_layers"]), V.LAYER_GROWTH_RATIO
    from meshpipeline.engines.cfmesh import cfmesh_runner as CF
    return 0, CF.DEFAULT_LAYER_GROWTH


def _of(mesher: str, inside: bool, c: dict[str, Any], wall_mm: float | None, room_mm: float) -> tuple[int, float | None, float | None]:
    """(count, growth, first layer in mm or None) of one layers command ({} for none), as this mesher's build reads it."""
    from meshpipeline.engines.bodyfit import plan as P
    from meshpipeline.engines.snappy import snappy_runner as SN
    first, total = (float(c[k]) if c.get(k) else None for k in ("first_mm", "total_mm"))
    if mesher == "snappy":
        from meshpipeline.engineer.routes.foam_cfd import _heights
        n, own, last = ((SN.INTERNAL_LAYERS, SN.INTERNAL_EXPANSION, SN.INTERNAL_LAST_LAYER_REL) if inside else
                        (SN.EXTERNAL_LAYERS, SN.EXTERNAL_EXPANSION, SN.EXTERNAL_LAST_LAYER_REL))
        n = int(c["count"]) if c.get("count") is not None else n
        g = _heights(c, n, own)[0]
        return n, g, P.asked_first(wall_mm, g, n, first=first, total=total, last_rel=last)[0] or None
    if mesher == "bodyfit":
        n = int(c["count"]) if c.get("count") is not None else P.DEFAULT_LAYERS
        g = float(c.get("growth") or P.DEFAULT_GROWTH)
        return n, g, P.asked_first(wall_mm, g, n, first=first, total=total, room_m=room_mm)[0] or None
    own, grown = _found_by_the_build(mesher)
    n = int(c.get("count") or 0) if c else own                # (their routes read a command with no count as none)
    grows = float(c.get("growth") or grown)
    if n > 0 and not first and total and grows:
        first = P.asked_first(None, grows, n, total=total)[0]
    return n, grows or None, first


#: what each mesher does with a first layer nobody asked for, where only its build finds the number
RULES = {
    "bodyfit": "the last layer is 0.4 of the wall cell",
    "snappy": "the last layer is a set share of the wall cell",
    "cfmesh": "no layers unless they are set; cfMesh splits its wall cell into the ones that are",
    "netgen": "the whole stack is a share of the cell at the narrowest wall",
    "vmtk": "the whole stack is a share of the passage's own radius, place by place",
}


def own_stacks(mesher: str, *, inside: bool, controls: list[dict[str, Any]] | None = None, parts: Iterable[str] = (),
               extent_mm: float | None = None, width_mm: float | None = None, bore_mm: float | None = None) -> dict[str, Any]:
    """What the plan's layers come to on this mesher: {"wall_mm", "wall_by", "wall_sure", "stacks", "rule"}, a stack each
    for the layers commands in force ({} of them: the mesher's own): {"id", "where", "count", "growth", "first_mm",
    "total_mm", "last_mm", "by": who set each}; and on a mesher that lays each command on its own faces, the wall no
    command names, as `rest`. `parts`: the part ids that together are the whole; `extent_mm`: its
    largest side; `width_mm`: its narrowest width (bodyfit/staging.narrowest_width); `bore_mm`: the narrowest inlet's
    diameter. A number not known before the build is None; `wall_sure` False: the build may take another wall cell."""
    from meshpipeline.engineer.controls import latest
    from meshpipeline.engines.bodyfit import plan as P
    from meshpipeline.engines.bodyfit.prism_layers import CONVERGE_SHARE
    ids, commands = {str(p) for p in parts}, latest(controls or [])
    wall, by, sure = _wall_cell(mesher, inside, commands, ids, extent_mm, width_mm, bore_mm)
    room = CONVERGE_SHARE * bore_mm / 2.0 if mesher == "bodyfit" and inside and bore_mm else float("inf")
    stacks = []
    asks = [c for c in commands if c.get("op") == "layers"]
    # (the hex core round a body: the wall no layers command names has none - routes/hexcore._layer_groups)
    rest = [{"op": "layers", "count": 0, "rest": True}] if mesher == "bodyfit" and not inside and asks and not any(
        _whole(c.get("where"), ids) for c in asks) else []
    for c in [*asks, *rest] or [{}]:
        n, g, first = _of(mesher, inside, c, wall, room)
        height = last = None
        if first is not None and g is not None and n > 0:
            height, last = P.stack_height(first, g, n), first * g ** (n - 1)
        asked = {k: bool(c.get(f)) for k, f in (("growth", "growth"), ("first_mm", "first_mm"), ("total_mm", "total_mm"))}
        stacks.append({
            "id": c.get("id"), "where": list(c.get("where") or ["all"]), "count": n, "growth": g, "first_mm": first,
            "total_mm": height if height is not None else float(c["total_mm"]) if c.get("total_mm") else None, "last_mm": last,
            **({"rest": True} if c.get("rest") else {}),
            "by": {"count": ASKED if c.get("count") is not None and not c.get("rest") else OWN, **{k: ASKED if v else OWN for k, v in asked.items()}}})
    return {"wall_mm": wall, "wall_by": by, "wall_sure": sure, "stacks": stacks, "rule": RULES.get(mesher, "")}


__all__ = ["ASKED", "OWN", "RULES", "own_stacks"]
