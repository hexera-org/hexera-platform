# Responsibility: Name a delivered FEA mesh by the elements it is made of.
# Owns: the words for each element kind and order.
# Boundaries: it reads the counts of what was built, never the route, the engine or what was asked for.
from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

FLAT: Final = frozenset({"triangles", "quads"})
#: the nodes of one element, where its kind and order leave no doubt (a quadratic quad has 8 or 9, a hexahedron 20 or 27)
NODES: Final[dict[tuple[str, int], int]] = {
    ("tetrahedra", 1): 4, ("tetrahedra", 2): 10, ("hexahedra", 1): 8, ("prisms", 1): 6, ("pyramids", 1): 5,
    ("triangles", 1): 3, ("triangles", 2): 6, ("quads", 1): 4}


def counted(quality: Mapping[str, Any] | None) -> dict[str, int]:
    """{kind: how many} of a delivered FEA mesh from its own quality record, the most first; {} when it was not counted."""
    q = quality if isinstance(quality, Mapping) else {}
    fea = q["fea"] if isinstance(q.get("fea"), Mapping) else {}
    panel = (q["engineer"] if isinstance(q.get("engineer"), Mapping) else {}).get("panel")
    plane = fea.get("plane")
    for kinds in (plane.get("kinds") if isinstance(plane, Mapping) else None, panel.get("kinds") if isinstance(panel, Mapping) else None):
        if isinstance(kinds, Mapping) and (got := {str(k): int(n) for k, n in kinds.items() if n}):
            return dict(sorted(got.items(), key=lambda kn: -kn[1]))
    return {}


def built(kinds: Mapping[str, int], order: int) -> str:
    """"Quadratic tetrahedra (10-node)", "Linear quads and triangles", "Quads, triangles and tetrahedra" (sheets beside solids
    have an order each, so none is said); "" when nothing was counted."""
    names = list(kinds)
    if not names:
        return ""
    said = " and ".join(x for x in (", ".join(names[:-1]), names[-1]) if x)
    if 0 < len(FLAT & set(names)) and set(names) - FLAT:
        return said[0].upper() + said[1:]
    nodes = NODES.get((names[0], order)) if len(names) == 1 else None
    return f"{'Quadratic' if order > 1 else 'Linear'} {said}" + (f" ({nodes}-node)" if nodes else "")


__all__ = ["FLAT", "NODES", "built", "counted"]
