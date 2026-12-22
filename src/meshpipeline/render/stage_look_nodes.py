# Responsibility: WHICH LOOK A PIPELINE NODE CARRIES (render/stage_looks, pure part): the steps Opus chooses a view for,
#   the kinds of node each pictures, and each node's `look` from the looks a run kept ({build (or PART): {step: look}}).
# Owns: PART, STEPS and attach (moved unchanged from render/stage_looks, which imports them back).
# Boundaries: pure - no store, no model, no clock. attach_data returns the nodes attach filled.
# Collaborates with: render/stage_looks.py, application/build_graph.py (graph_of).
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

#: the CAD steps' looks (CAD in, Check, Repair) are the part's, not a build's
PART = "part"
#: a look's step -> the kinds of node it pictures
STEPS = {"cad": ("cad", "check", "repair"), "surface": ("surface",), "volume": ("volume",), "layers": ("layers",),
         "far_field": ("far_field",), "quality": ("quality", "review", "fix")}


def attach(nodes: Sequence[dict[str, Any]], looks: Mapping[str, Mapping[str, Any]] | None) -> None:
    """Each node's `look` (in place): Opus's view of its own build's step, the part's for the CAD steps."""
    of = {kind: step for step, kinds in STEPS.items() for kind in kinds}
    for n in nodes:
        step = of.get(str(n.get("kind")))
        got = ((looks or {}).get(PART if step == "cad" else str(n.get("build") or "")) or {}).get(step or "")
        if got:
            n["look"] = got


def attach_data(nodes: list[dict[str, Any]], looks: Mapping[str, Mapping[str, Any]] | None = None
                ) -> list[dict[str, Any]]:
    """`attach`, with the nodes it filled returned (`looks` None when left out)."""
    attach(nodes, looks)
    return nodes


__all__ = ["PART", "STEPS", "attach", "attach_data"]
