# Responsibility: A THIN SHEET'S BUILD THAT FAILED OUTSIDE THE STOPS IT ASKS OPUS AT ITSELF (engines/shell_spot: its walls, the gaps between them, a face, the mesh): what Opus can do about it, and the command it becomes.
# Owns: the stage's name and the ways at such a stop. Sizes, thickness and what each part is meshed as are the route's ordinary commands (set_*), told as such.
# Boundaries: nothing is built here. engineer/routes/sheet_fea hands the command to the build, which carries it out before its first step (engines/shell_run.FIRST).
# Collaborates with: contracts/fix_spot.py (the one tool), engineer/routes/gmsh_fea.py (which step stopped), engineer/controls.py (the command's check).
from __future__ import annotations

from typing import Any

from meshpipeline.contracts import fix_spot as FX
from meshpipeline.contracts.fix_spot import Way
from meshpipeline.engineer.spot import read
from meshpipeline.engines import shell_spot as SHELL

OP, FILE, HOWS = FX.OP, FX.FILE, ("join",)
#: the stop's own mark (engineer/routes/gmsh_fea.unforeseen)
STAGE = "thin sheet"


def step(raw: dict[str, Any]) -> str:
    return "the thin sheet"


def ways(raw: dict[str, Any]) -> dict[str, Way]:
    """Every tool of a sheet, by contracts/fix_spot's names: what can be given before a build, then what waits for a stop in it."""
    walls = SHELL.ways({"stage": "mid-surface", "later": True, "drawn": raw.get("drawn")})
    ahead = "it works at a stop inside the build, which asks you there; this one failed at none, so there is no face to work on yet"
    later = {k: w for k, w in {**(SHELL.ways({"stage": "solid parts"}) if raw.get("solids") else {}),
                               **SHELL.ways({"stage": "faces", "later": True})}.items() if k not in (*walls, "give_up")}
    return {**walls, "repair": Way(),
            **{k: Way(w.says, by=w.by, needs=w.needs, takes=w.takes, more=w.more,
                      cannot=ahead + (": set_size gives a place its size" if k == "size" else ""))
               for k, w in later.items()}}


def own(a: dict[str, Any], raw: dict[str, Any]) -> dict[str, Any]:
    """Opus's answer as this route's command."""
    fix = {k: v for k, v in SHELL.own(a, {"stage": "mid-surface"}).items() if k != "why"}
    if a["how"] == "script":
        return {"op": "script", "code": fix["code"], "for": STAGE}
    return {"op": OP, **fix}


def problems(c: dict[str, Any]) -> list[str]:
    """What is wrong with the command, for its check (engineer/controls)."""
    if c.get("how") not in HOWS:
        return ["how: one of " + ", ".join(HOWS)]
    pairs = c.get("walls_out") or []
    if not isinstance(pairs, list) or any(not isinstance(p, list | tuple) or len(p) != 2 for p in pairs):
        return ["walls_out: pairs of CAD faces that are not a wall"]
    return [] if c.get("plates") is False or c.get("slivers") is False or pairs else [
        "walls: more needs plates false, slivers false, or walls_out"]


__all__ = ["FILE", "HOWS", "OP", "STAGE", "own", "problems", "read", "step", "ways"]
