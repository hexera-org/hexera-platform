# Responsibility: HEXAHEDRA MADE BY SPLITTING, FIXED WHERE THE SPLIT FAILED: the filled tetrahedra are kept, Opus is told the
#   places, and after its fix only the splitting is done again.
# Owns: the step's name (STAGE), its command (OP), the ways at its stop and what is wrong with one; the step itself with its
#   fixes on it (run).
# Boundaries: it splits nothing and checks nothing itself: engineer/split_hex does, the same for our split and for a script's.
# Collaborates with: contracts/fix_spot.py (the one tool), engineer/filled.py (the fill kept), engineer/spot.py (the steps before),
#   engineer/routes/gmsh_fea.py (the build), engineer/controls.py (the command's check).
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from meshpipeline.contracts import fix_spot as FX
from meshpipeline.contracts.fix_spot import Way
from meshpipeline.engineer import filled as FILLED
from meshpipeline.engineer import split_hex as SPLIT
from meshpipeline.engineer import spot as SPOT
from meshpipeline.engineer.spot import read

OP, FILE, HOWS = "fix_split", FX.FILE, ("again", "script")
#: the stop's own mark (engineer/routes/gmsh_fea.fixer_of)
STAGE = "splitting into hexahedra"


def step(raw: dict[str, Any]) -> str:
    return STAGE


def ways(raw: dict[str, Any]) -> dict[str, Way]:
    """Everything that can be done to the split, by contracts/fix_spot's names; the steps before it have theirs (earlier)."""
    kept = bool(raw.get("filled_kept"))
    flat = [p for p in raw.get("places") or [] if isinstance(p, dict) and "volume_mm3" in p]
    again = Way(("the filled tetrahedra that were kept" if kept else "the parts filled again as they were (no fill was kept), and those tetrahedra")
                + " split another way, the whole mesh. straight: every new node on the straight edges and faces of its tetrahedron, no "
                "point of the CAD asked for; on a curved face the boundary is then off the CAD, by how much is measured and told. gmsh: "
                "gmsh's own split, its new nodes on the CAD and none moved after. Every hexahedron is checked the same way. "
                "It stays the way to split in the builds that go on from here", by=SPLIT.BY, needs=("by",),
                cannot=f"{len(flat)} of the tetrahedra are flat or inside out, and such a one splits into no valid hexahedra in any "
                       "way: it can once they are changed" if flat else "")
    if not kept:
        return {"again": again, "script": SPOT._whole(raw), "repair": Way()}
    return {"again": again, "script": Way(
        "gmsh is open on the part (mm) with the whole filled mesh on it, straight tetrahedra under the numbers of the stop, each node "
        "and element on its own face, edge or part; PLACES are the stop's, PART the part's file (BREP, mm; None for a part read from "
        "triangles), np is numpy, CORES the cores you have. Move, swap, cut or "
        "make anew what you want there. Leave tetrahedra and the build splits them; leave hexahedra and they are taken as they are. "
        "The parts' volume and every hexahedron are checked after it", needs=("code",)),
        "repair": Way()}


def earlier(raw: dict[str, Any]) -> dict[str, tuple[Any, dict[str, Any]]]:
    """The steps before this one, which stood and can be made otherwise (contracts/fix_spot.steps_before)."""
    kept = {k: v for k, v in raw.items() if k != "stage"}
    surface, fill = {**kept, "kind": "made"}, {**kept, "kind": "volume", "faces": []}
    return {SPOT.step(r): (SPOT, r) for r in (surface, fill)}


def own(a: dict[str, Any], raw: dict[str, Any]) -> dict[str, Any]:
    """Opus's answer as this step's own command; with no fill kept, its script is for the whole part."""
    if a["how"] == "again":
        return {"op": OP, "how": "again", "by": a["by"]}
    if not raw.get("filled_kept"):
        return SPOT.own({"how": "script", "code": a["code"]}, raw)
    return {"op": OP, "how": "script", "code": a["code"]}


def problems(c: dict[str, Any]) -> list[str]:
    """What is wrong with the command, for its check (engineer/controls)."""
    if c.get("how") not in HOWS:
        return ["how: one of " + ", ".join(HOWS)]
    if c["how"] == "again":
        return [] if c.get("by") in SPLIT.BY else ["by: one of " + ", ".join(SPLIT.BY)]
    return [] if str(c.get("code") or "").strip() else ["code: the python to run"]


def _stopped(stop: SPOT.Stopped, held: FILLED.Held, folder: Path | None) -> SPOT.Stopped:
    """The stop, with the fill back in the model and on disk, and the surface beside it for the steps before."""
    held()
    keeps = folder is not None and (FILLED.kept(folder) or held.keep(folder, STAGE))
    if folder is not None and not (Path(folder) / SPOT.SURFACE).exists():
        SPOT.keep(held._gmsh, folder)
    stop.more.update(stage=STAGE, **(FILLED.KEPT if keeps else {}))
    return stop


def run(gmsh, floor: float, *, fixes: list[dict[str, Any]] | None = None, applied: list[dict[str, Any]] | None = None,
        folder: Path | None = None, cores: int = 1, again: bool = False) -> str:
    """The filled mesh in the model split into hexahedra, with Opus's fixes on it, every one valid; the build's note. Raises
    engineer/spot.Stopped with every place when it fails, the fill as it was before the split. `again`: the fill is the one a
    stopped build kept, so its earlier fixes are in it already and only the last is made."""
    held, whole = FILLED.hold(gmsh), ""
    if folder is not None:                      # (before the split: a mesher that dies in it has no last word)
        held.keep(folder, STAGE)
    todo = list(fixes or [])
    ways_to_split = [c for c in todo if c.get("how") == "again"]
    by = str(ways_to_split[-1]["by"]) if ways_to_split else ""

    def row(c: dict[str, Any], done: bool, note: str) -> None:
        if applied is not None:
            applied.append({"id": c.get("id"), "op": OP, "done": done, "note": note})
    for c in ways_to_split[:-1]:
        row(c, False, f"split by {by} since")
    if not again:                       # (a script is for the very mesh it was written on: its node numbers, its places)
        for c in todo:
            if c.get("how") == "script":
                row(c, False, f"not run: it was written for the filled mesh of {c.get('base')}, and the parts were filled again since")
    for c in [c for c in todo[-1:] if again and c.get("how") == "script"]:
        at = (read(Path(folder).parent / str(c["base"])) or {}).get("at_mm") if folder is not None and c.get("base") else []
        try:
            printed = FILLED.scripted(gmsh, str(c.get("code") or ""), cores=cores, places=at)
            whole = SPLIT.hexahedra(gmsh)       # ("" while it is still to be split)
        except Exception as exc:
            # (a script that only read the mesh is no fix that failed)
            why = str(exc) if getattr(exc, "looked", False) else f"this fix did not work ({exc}); the filled mesh is as it was before it"
            print(f"split: {why}", file=sys.stderr)
            row(c, False, why)
            raise _stopped(SPOT.Stopped(why, getattr(exc, "faces", []), getattr(exc, "parts", []), getattr(exc, "at", []), kind="fix",
                                        count=getattr(exc, "count", 0), places=getattr(exc, "places", None)), held, folder) from exc
        row(c, True, f"your script ran on the filled mesh{printed}" + (f"; {whole}" if whole else ""))
        if not whole:
            held = FILLED.hold(gmsh)            # (the fill as the script left it: what the split is made of, and goes on from)
            if folder is not None:
                held.keep(folder, STAGE)
    if not whole:
        print("splitting the tetrahedra into hexahedra", flush=True)
        try:
            whole = SPLIT.words(SPLIT.split(gmsh, floor, by))
            if by:
                row(ways_to_split[-1], True, whole)
        except SPOT.Stopped as stop:
            if by:
                row(ways_to_split[-1], False, f"split by {by}, which stopped too: {stop}")
            raise _stopped(stop, held, folder) from stop.__cause__
    if folder is not None:
        FILLED.forget(folder)
    return whole


__all__ = ["FILE", "HOWS", "OP", "STAGE", "earlier", "own", "problems", "read", "run", "step", "ways"]
