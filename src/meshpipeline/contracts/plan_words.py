# Responsibility: The words a plan's engine and elements are said in, wherever a plan is said: the plan card, the count
#       line and the chat (NOTE-spec20, NOTE-xx).
# Boundaries: words over plain values; it plans nothing and reads nothing.
# Collaborates with: application/model_spec.py and application/plan_cost.py (which re-export them),
#                    agents/intake/reply_plan.py (the plan as the chat is told it).
from __future__ import annotations

from collections.abc import Sequence

#: NOTE-xx: the element as the plan hands it to the mesher, in plain words
ELEMENT_WORDS = {1: "4-node (linear) tetrahedra", 2: "10-node (quadratic) tetrahedra"}

#: NOTE-spec20: the plan card's engine and element words for a model whose parts are not all tetrahedra - the card
#: said "Engine: tetrahedral or shell mesh", "Elements: Tetrahedra, 10-node" and "Tetrahedral or shell mesh can mesh
#: this part" under "Use a hexahedral solid mesh" (dev, 11 Dec, cs_00005044)
PLAN_HEX_ENGINE = "hex mesh (hexahedra where the part sweeps)"
PLAN_HEX_ELEMENTS = "8-node hexahedra where the part sweeps; tetrahedra where it does not"


def tetrahedra_words(order: int) -> str:
    """The tetrahedra of an element order; an order with no words of its own is just "tetrahedra". Pure."""
    return ELEMENT_WORDS.get(order, "tetrahedra")


def plan_engine_words(kinds: Sequence[str] | None) -> str:
    """The engine as the plan card names it for a model of these treatments; "" when the stage's own name stands
    (every part a tetrahedral solid, or every part a shell). Pure."""
    k = set(kinds or ())
    if "solid_hex" in k and "shell" in k:
        return "shell and hex mesh"
    if "solid_hex" in k:
        return PLAN_HEX_ENGINE
    if "shell" in k and "solid" in k:
        return "shell and solid mesh"
    return ""


def plan_element_words(kinds: Sequence[str] | None) -> str:
    """The elements of a plan `plan_engine_words` names: hexahedra, with the tetrahedra of its other solid parts, or
    plates beside tetrahedra. Pure."""
    k = set(kinds or ())
    if "solid_hex" in k:
        return PLAN_HEX_ELEMENTS + ("; tetrahedra on the other solid parts" if "solid" in k else "")
    return "plate elements on the shell parts, tetrahedra on the solid parts"


__all__ = ["ELEMENT_WORDS", "PLAN_HEX_ELEMENTS", "PLAN_HEX_ENGINE", "plan_element_words", "plan_engine_words",
           "tetrahedra_words"]
