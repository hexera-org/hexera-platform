# Responsibility: what gmsh's own log and messages name: the faces, edges and parts it was on.
# Owns: reading gmsh's wording. It never sees a user's words.
# Collaborates with: engineer/spot.py (where a build that died or hung was).
from __future__ import annotations

import re


def fillings(log: str) -> list[str]:
    """The parts of each volume fill the build's log says it began ("P1 P2"), in order."""
    return re.findall(r"^filling: ([P\d ]+)$", log, re.M)


def meshings(log: str) -> list[tuple[str, int]]:
    """Each face ("surface") or edge ("curve") gmsh began to mesh, in order, with its number."""
    return [(what, int(n)) for what, n in re.findall(r"Meshing (surface|curve) (\d+)", log)]


def named(message: str) -> list[tuple[str, int]]:
    """The faces, edges and volumes a gmsh message names."""
    return [(what, int(n)) for what, n in re.findall(r"\b(surface|curve|volume) (\d+)\b", message)]
