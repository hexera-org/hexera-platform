# Responsibility: WHERE A BUILD STOPPED, as its own record says it, small enough to be kept with the run: the step in words, the
#   Pipeline's step it belongs to, how much was wrong there, and what of the last fix's places is cured.
# Owns: which step of the Pipeline each step of every mesher is (AT; a step it does not name is told by the last thing the
#   mesher did). Never by the kind of command that is tried there: a layer command can mend a stop of the finished cells.
# Boundaries: reads the stop (contracts/fix_spot) and the build's own steps; measures and decides nothing.
# Collaborates with: engineer/session.py (the stop and its step's code), engineer/build_trace.py (keeps it),
#   application/build_graph_fixes.py (puts the mark and the fixes at that step).
from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from meshpipeline.contracts.narration import STAGES

#: a step's words (each step's own step()) -> the Pipeline's step. "": told by the mesher's own last step
AT = {
    # gmsh (engineer/spot, curve_spot, split_spot, plane_spot, sheet_spot)
    "the part, before it was meshed": "surface", "before any face was meshed": "surface", "the surface mesh": "surface",
    "filling the volume": "volume", "the mesh of the whole part": "", "curving onto the part's faces": "volume",
    "splitting into hexahedra": "volume", "finding the part's flat section": "surface", "the edges of the 2D section": "surface",
    "the 2D section": "surface", "the thin sheet": "surface", "reading the part": "surface",
    # the wall every flow mesh starts from, and what follows it on the hex core (cfd_wall, routes/hexcore_spot)
    "the wall surface": "surface", "building the cubes": "volume", "the wall layers": "layers",
    "the fill between the layers and the cubes": "volume", "joining the cubes to the layers' fill": "volume",
    "the finished cells": "quality", "the machine's memory": "", "an opening of the finished mesh": "quality",
    "putting the separate spaces side by side": "volume", "writing the finished cells as OpenFOAM's mesh": "volume",
    "a step that came to no result": "", "after the wall": "volume",
    # snappyHexMesh and the programs round it, and the meshers that stop as it does (foam_spot, surface_fix)
    "the surface handed to the mesher": "surface", "making the mesh": "", "cutting the cells to the part": "volume",
    "moving the wall onto the part": "volume", "adding the wall layers": "layers", "reading the part's sharp edges": "surface",
    "laying the background cells": "far_field", "sharing the background cells out over the cores": "far_field",
    "giving areas of the wall their own layers": "layers", "putting the areas of the wall together": "volume",
    "putting the cores' parts of the mesh together": "volume", "preparing or reading a step": "",
    "checking the finished mesh": "quality", "the finished mesh": "quality", "planning the mesh": "surface",
    "writing the case": "volume", "measuring the finished mesh": "quality",
}
#: the mesher steps of the far field and the layers; every other step is its narration kind's
FAR_FIELD, LAYERS = ("background",), ("layers",)
#: narration kinds that mesh the surface, and those that say nothing of where a build was (a machine, files)
SURFACE_KINDS, ASIDE = ("read", "measure", "refine"), ("machine", "export", "plan")


def of_step(key: str) -> str:
    """The Pipeline's step a mesher step (contracts/narration.STAGES) belongs to, "" for one that is part of none."""
    if key in FAR_FIELD:
        return "far_field"
    if key in LAYERS:
        return "layers"
    kind = STAGES.get(key, ("fill",))[0]
    return "" if kind in ASIDE else "surface" if kind in SURFACE_KINDS else "volume"


def last_of(steps: Iterable[Any]) -> str:
    """The Pipeline's step a build was in when its mesher said its last word, "" when it said none."""
    at = [n for s in steps or [] if isinstance(s, Mapping) and s.get("key") and (n := of_step(str(s["key"])))]
    return at[-1] if at else ""


def record(raw: Mapping[str, Any], words: str, steps: Iterable[Any] = (), *, not_run: bool = False) -> dict[str, Any]:
    """The stop `raw` (contracts/fix_spot), whose step is said as `words`, of a build with these mesher `steps`. `not_run`: the
    fix itself did not work, so what stopped before it still stands. `broke_off`: the stop's own mark that its program died there."""
    spots = raw.get("spots") or raw.get("places_in_all") or (len(raw["places"]) if isinstance(raw.get("places"), list) else None)
    fixed = raw.get("of_the_places_fixed") or {}
    out = {"at": AT.get(words, "") or last_of(steps) or "surface", "step": words, "kind": raw.get("kind"), "count": raw.get("count"),
           "spots": spots, "broke_off": raw.get("broke_off") is True, **{k: fixed.get(k) for k in ("were", "cured", "still")}, "not_run": not_run}
    return {k: v for k, v in out.items() if v not in (None, "", False)}


__all__ = ["ASIDE", "AT", "FAR_FIELD", "LAYERS", "SURFACE_KINDS", "last_of", "of_step", "record"]
