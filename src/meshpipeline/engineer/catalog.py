# Responsibility: Describe every engine to the model by what it is good at - its cells, speed, layers and limits - so the model chooses the engine from what the user MEANS ("polyhedral cells", "keep it all hexahedra", "something faster", "whatever Fluent would give me"), never from a word list.
# Boundaries: descriptions and the one check code makes on a choice: the engine exists and can do this kind of job.
# Collaborates with: engineer/tools.py (set_engine, look_engines), engineer/prompts.py, engineer/session.py (routes).
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

#: The reason Opus reads when it sets gmsh on a CFD part (end_to_end R3, wave 6): the fact, never "gmsh does not make
#: CFD meshes" - a typed gmsh CFD run IS built, by gmsh's own plan, and said as not Opus's and not reviewed
#: (engines/cfd_engineer.GMSH_TYPED_LINE).
GMSH_CFD_NO_ROUTE = ("gmsh has no Opus CFD route yet: a gmsh CFD mesh is built by gmsh's own plan, never by you, and "
                     "nobody reviews it. Build with the closest connected CFD engine and say plainly that gmsh is not "
                     "the one building it, and why")

#: name -> what the model reads. `purposes`: the jobs it can do. `name_user_reads`: what the one plan line says.
ENGINES: dict[str, dict[str, Any]] = {
    "gmsh": {
        "name_user_reads": "gmsh",
        "purposes": ["fea"],
        "default_for": "fea",
        # a purpose its own plan builds with no Opus route: the reason Opus reads when it sets it (check_choice)
        "no_route_for": {"cfd": GMSH_CFD_NO_ROUTE},
        "cells": "tetrahedra, linear or quadratic (10-node); hexahedra on parts made of blocks or sweeps",
        "layers": "none (an FEA solid mesh has no boundary layers)",
        "speed": "fast: seconds to a few minutes for most parts",
        "good_for": "structural FEA solids and bonded assemblies; follows the CAD faces exactly; any size anywhere, "
                    "graded sizes, element counts",
        "limits": "all-hexahedra only where the shape splits into blocks; quadratic elements are slower to solve",
    },
    "bodyfit": {
        "name_user_reads": "hex core",
        "purposes": ["cfd"],
        "default_for": "cfd",
        "cells": "round a body: a block of hexahedra filling the air, prism boundary layers on the wall, and a thin "
                 "band of tetrahedra joining the two; through a part: prism layers on the wall, hexahedra in the "
                 "middle of the passages wide enough for them and tetrahedra round them and in the narrow ones",
        "layers": "yes: gmsh prism layers on the wall (snappy layers as a fallback)",
        "speed": "medium: minutes for most bodies",
        "good_for": "flow round a body or through a part; mostly hexahedra with a body-fitted wall and clean layers; the "
                    "default for CFD",
        "limits": "a file that is not one closed solid (or a triangle file) is wrapped first, so the wall is the "
                  "wrap's, not the CAD's own faces (each build's facts say which); refinement inside the air steps in "
                  "halvings of the hexahedra",
    },
    "snappy": {
        "name_user_reads": "snappyHexMesh",
        "purposes": ["cfd"],
        "cells": "hexahedra cut to the wall, with split-hexahedra and polyhedra where cells are cut",
        "layers": "yes, added after snapping (coverage can be partial on sharp edges)",
        "speed": "medium to slow on big bodies",
        "good_for": "hex-dominant CFD on dirty or complex geometry; polyhedral cells at the wall; the OpenFOAM "
                    "standard",
        "limits": "refinement goes in halvings of the base cell; the wall is snapped, not exact",
    },
    "cfmesh": {
        "name_user_reads": "cfMesh",
        "purposes": ["cfd"],
        "cells": "hexahedra inside, polyhedra at the wall",
        "layers": "yes",
        "speed": "fast for its size",
        "good_for": "a quick hex-dominant CFD mesh with polyhedra at the boundary",
        "limits": "refinement in halvings; layers can thin at sharp corners",
    },
    "vmtk": {
        "name_user_reads": "VMTK",
        "purposes": ["cfd"],
        "cells": "flow through a part only: tetrahedra sized from the local radius of each passage, prism layers on "
                 "the wall, each opening capped as a named patch",
        "layers": "yes: prism layers on the whole wall (a layered fill that does not complete drops to fewer, said)",
        "speed": "medium: minutes for most vessels and ducts",
        "good_for": "tubular and branching passages - vessels, pipes, bends, manifolds - where a uniform size starves "
                    "the narrow branches or floods the wide ones",
        "limits": "no far field (never round a body); a chamber much wider than its pipes gains nothing; at least 12 "
                  "cells across every passage",
    },
    "netgen": {
        "name_user_reads": "Netgen",
        "purposes": ["cfd"],
        "cells": "flow through a part only: tetrahedra sized from each passage's own width, prism layers on the wall, "
                 "every opening a named patch",
        "layers": "yes: one prism stack on the whole wall (a thinner stack, then none, only when the one before gives "
                  "no valid mesh, said)",
        "speed": "medium",
        "good_for": "internal passages of any shape - housings, plenums, ducts - sized from the local passage width",
        "limits": "no far field (never round a body); one layer stack for the whole wall",
    },
    "shell": {
        "name_user_reads": "the shell mesher",
        "purposes": ["fea"],
        "cells": "mid-surface shell elements (quads and triangles) on thin-walled parts",
        "layers": "none",
        "speed": "medium",
        "good_for": "thin sheet parts when the user asks for a shell or mid-surface mesh",
        "limits": "only when the user asks for shells; solids stay solid otherwise. Their words go to it unchanged",
    },
}


def describe(purpose: str | None = None) -> list[dict[str, Any]]:
    """The engines the model may choose from, by meaning."""
    rows = []
    for name, e in ENGINES.items():
        if purpose and purpose not in e["purposes"]:
            continue
        rows.append({"engine": name, **{k: v for k, v in e.items() if k not in ("default_for", "no_route_for")},
                     "default": e.get("default_for") == purpose})
    return rows


def default_engine(purpose: str) -> str:
    return next((n for n, e in ENGINES.items() if e.get("default_for") == purpose), "gmsh")


def connected(routes: Mapping[str, Any]) -> set[str]:
    """The engines a session can settle: its own routes, the shell hand-off, and the engines its routes say the run
    builds (`also_builds`: the CFD chat builds nothing, so a typed snappyHexMesh or cfMesh it settles is built by the
    run, engines/cfd_engineer)."""
    out = set(routes) | {"shell"}
    for route in routes.values():
        out |= {str(e) for e in getattr(route, "also_builds", ()) or ()}
    return out


def check_choice(name: str, purpose: str, routes: set[str]) -> tuple[bool, str]:
    """Whether the engine can do this job here; the reason the model reads when it cannot."""
    e = ENGINES.get(name)
    if e is None:
        return False, f"no engine called {name!r}; choose one of {', '.join(ENGINES)}"
    if purpose in (e.get("no_route_for") or {}):
        return False, str(e["no_route_for"][purpose])
    if purpose not in e["purposes"]:
        return False, f"{e['name_user_reads']} does not make {purpose.upper()} meshes; do the closest and say so"
    if name not in routes:
        return False, (f"{e['name_user_reads']} is not connected to the engineer in this build; use the closest "
                       f"connected one ({', '.join(sorted(r for r in routes if purpose in ENGINES.get(r, {}).get('purposes', [])))}) "
                       "and tell the user")
    return True, ""


def line(name: str, as_asked: bool) -> str:
    """The one plan line: "Engine: X" (", as you asked" when the user's meaning chose it)."""
    shown = ENGINES.get(name, {}).get("name_user_reads", name)
    return f"Engine: {shown}" + (", as you asked" if as_asked else "")
