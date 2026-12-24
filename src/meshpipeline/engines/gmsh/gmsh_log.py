# Responsibility: what gmsh's own log and messages name: the faces, edges and parts it was on.
# Owns: reading gmsh's wording. It never sees a user's words.
# Collaborates with: engineer/spot.py (where a build that died or hung was).
from __future__ import annotations

import re

#: printed before gmsh is given faces to mesh as one, a line for each group (engines/gmsh/as_one)
AS_ONE_SAID = "meshed as one: {}"


def as_one(log: str) -> list[int]:
    """The faces of the group gmsh was meshing as one when this log ends; none when it was on something else."""
    began = log.rfind("\n" + AS_ONE_SAID.format("F"))
    if began < 0 or "Done meshing 2D" in log[began:]:
        return []
    return [int(n) for n in re.findall(r"F(\d+)", log[began + 1:].split("\n", 1)[0])]


def fillings(log: str) -> list[str]:
    """The parts of each volume fill the build's log says it began ("P1 P2"), in order."""
    return re.findall(r"^filling: ([P\d ]+)$", log, re.M)


def unrolled(log: str) -> dict[int, int]:
    """{the number gmsh gives a face's unrolled copy: the face} (engineer/flat_face)."""
    return {int(copy): int(face) for line in re.findall(r"^unrolled: ([F\d= ]+)$", log, re.M)
            for face, copy in re.findall(r"F(\d+)=(\d+)", line)}


def meshings(log: str) -> list[tuple[str, int]]:
    """Each face ("surface") or edge ("curve") gmsh began to mesh, in order, with its number."""
    copies = unrolled(log)
    return [(what, copies.get(int(n), int(n)) if what == "surface" else int(n))
            for what, n in re.findall(r"Meshing (surface|curve) (\d+)", log)]


def cut_again(log: str) -> list[int]:
    """The faces whose triangles came out inside out, so that gmsh cut every edge round them finer and made them again."""
    copies = unrolled(log)
    return list(dict.fromkeys(copies.get(int(n), int(n))
                              for n in re.findall(r"Serializing surface (\d+) and refining all its bounding edges", log)))


def named(message: str) -> list[tuple[str, int]]:
    """The faces, edges and volumes a gmsh message names."""
    return [(what, int(n)) for what, n in re.findall(r"\b(surface|curve|volume) (\d+)\b", message)]
