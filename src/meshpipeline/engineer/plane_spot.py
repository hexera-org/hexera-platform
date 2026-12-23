# Responsibility: THE 2D SECTION OPUS FIXES WHERE IT STOPS (Areen, 22 Dec: at every failure Opus has every tool and its own script): what can be done when a flat section's mesh fails, and the command it becomes.
# Owns: the ways at such a stop. The sizes, groups and the elements' kind are the route's ordinary commands (set_*), told as such.
# Boundaries: no gmsh here: the script runs in engineer/routes/plane_fea on the section's own faces, locked down (engineer/spot._script).
# Collaborates with: contracts/fix_spot.py (the one tool), engineer/routes/gmsh_fea.py (which step stopped), engineer/routes/plane_fea.py.
from __future__ import annotations

from typing import Any

from meshpipeline.contracts.fix_spot import Way

#: the stop's own mark (engineer/routes/gmsh_fea.unforeseen)
STAGE = "2D section"


def step(raw: dict[str, Any]) -> str:
    return "the 2D section"


def ways(raw: dict[str, Any]) -> dict[str, Way]:
    """Everything that can be done to the section, by contracts/fix_spot's names."""
    return {"script": Way("it meshes the section: gmsh is open on the part (mm) with the section's edges meshed at their sizes, "
                          "FACES (the section's, empty) and CURVES (the ones only they bound, empty), np is numpy; leave triangles "
                          "or quads on FACES, joined to the nodes on the edges (generate(2) is run for what you leave empty). The "
                          "set_* sizes hold on the edges it is given; inside, set your own", needs=("code",)),
            "size": Way(cannot="nothing is kept of a section to size in one place: set_size on its faces or edges, and build again"),
            "repair": Way()}


def own(a: dict[str, Any], raw: dict[str, Any]) -> dict[str, Any]:
    """Opus's answer as this route's command."""
    return {"op": "script", "code": a["code"]}


__all__ = ["STAGE", "own", "step", "ways"]
