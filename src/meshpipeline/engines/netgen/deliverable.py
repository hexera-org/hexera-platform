# Responsibility: Define what a complete Netgen delivery contains, and detect an incomplete one.
# Boundaries: membership (boundary types are judged in engines/boundary_types); an owner file alone is not a delivered polyMesh.
# ENGINE-LOCAL copy of engines/cfmesh/deliverable.py (each OpenFOAM-family bundle owns its stack; divergence allowed).
# Netgen hands over a finished polyMesh (gmshToFoam), so the delivery, quality and solvability machinery is cfMesh's;
# comments that tell cfMesh's history are kept as they were.
from __future__ import annotations

import re
from pathlib import Path

#: Every file `checkMesh` and a solver need before the mesh is readable at all.
POLYMESH_COMPONENTS: tuple[str, ...] = ("boundary", "faces", "neighbour", "owner", "points")

#: OpenFOAM boundary entries are `<name>` on its own line, then `{` on the next. `\s*` not `\s+`:
#: cfMesh writes patch names at column 0 where snappy indents them.
_ENTRY = re.compile(r"^\s*([A-Za-z_]\w*)\s*\n\s*\{", re.M)


def polymesh_dir(workspace) -> Path:
    return Path(workspace) / "constant" / "polyMesh"


def polymesh_problems(workspace) -> tuple[str, ...]:
    poly = polymesh_dir(workspace)
    if not poly.is_dir():
        return ("no constant/polyMesh directory",)
    problems: list[str] = []
    for component in POLYMESH_COMPONENTS:
        path = poly / component
        if not path.is_file():
            problems.append(f"missing {component}")
        elif path.stat().st_size == 0:
            problems.append(f"empty {component}")
    return tuple(problems)


def delivery_problem(workspace) -> str:
    problems = polymesh_problems(workspace)
    if not problems:
        return ""
    return ("[NETGEN] constant/polyMesh is incomplete - " + ", ".join(problems)
            + ". The mesh build did not finish (a killed, timed-out or cancelled run leaves a "
              "partial polyMesh); re-run the mesh.")


def boundary_patch_names(workspace) -> list[str]:
    b = polymesh_dir(workspace) / "boundary"
    if not b.exists():
        return []
    return [n for n in _ENTRY.findall(b.read_text(errors="replace")) if n != "FoamFile"]


__all__ = ["POLYMESH_COMPONENTS", "boundary_patch_names", "delivery_problem", "polymesh_dir", "polymesh_problems"]
