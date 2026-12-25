# Responsibility: The flow conditions sentence exactly as the older intake's conditions step wrote it into a plan's
#   request_txt (CFDREQ-8), for tests of the readers that still read it from a stored plan (contracts/flow_conditions
#   .read, engines/cfd_requirements). The writer itself went in wave 12 (nothing in the product writes it any more).
# Boundaries: plain strings only; the words are the old writer's literal words.
from __future__ import annotations

#: the two wall treatments as the sentence said them (contracts/flow_conditions.WALL_WORDS)
WALLS = {"functions": "wall functions (y⁺ 30–300)", "resolved": "a resolved wall (y⁺ ≈ 1)"}
#: what the first layer does, as the sentence said it: wall functions the user chose, a resolved wall, wall functions
#: only accepted, and a fluid with no viscosity known
HOW_FUNCTIONS = "the first layer is sized for y⁺ ≈ 50, inside 30–300, at that speed"
HOW_RESOLVED = "the first layer is sized for y⁺ ≈ 1 at that speed"
HOW_ACCEPTED = ("the first layer is sized for wall functions (its cell centre at y⁺ about 50) at that speed; where "
                "the cells a passage needs at the wall are too fine for that, the wall is resolved instead (y⁺ about "
                "1), and the result says which")


def stored(fluid: str, speed: str, wall: str, *, internal: bool, wall_said: bool = True, how: str = "") -> str:
    """"Fluid: <fluid> at <speed>[ at the inlet]. Near the walls: <wall>; <what the first layer does>." as a stored
    plan carries it. `how`: the first layer's words when they were neither of the usual ones (a reason it kept the
    mesher's own sizing)."""
    if not how:
        how = HOW_RESOLVED if wall == "resolved" else (HOW_FUNCTIONS if wall_said else HOW_ACCEPTED)
    return (f"Fluid: {fluid} at {speed}{' at the inlet' if internal else ''}. Near the walls: {WALLS[wall]}; "
            f"{how}.")
