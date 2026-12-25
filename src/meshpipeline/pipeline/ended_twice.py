# Responsibility: What the run goes on with in place of a step that ended two workers: what that step gives when it fails.
# Owns: the answer in place of the CAD repair and of the last check of a finished mesh. Every other step has none: the run ends there.
# Boundaries: it runs nothing and judges nothing; what is not known is said as not known.
# Collaborates with: contracts/ended_twice.py (which step it is), pipeline/graph.py (asks before each step),
#   application/post_gate_rescue.py (a mesh the checks passed is handed over whatever step ends after them).
"""THE FINISHED MESH IS HANDED OVER, and what the step would have said is told as not known. A part whose repair ended the program
twice is meshed as it was given."""
from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from meshpipeline.contracts import ended_twice as ET

logger = logging.getLogger(__name__)

#: the kind of check it is, in the record of what did not pass
NOT_RUN = "last_check"


def _checked(state: Mapping[str, Any]) -> dict[str, Any] | None:
    """A mesh Opus built, looked at and delivered, with the run's own last check of it not known; None when there is none."""
    from meshpipeline.pipeline import opus_run
    from meshpipeline.pipeline.engine_fallback import GATE_CONCERN
    if state.get("geometry_unsuitable_reason") or not opus_run.builds(state):
        return None
    words = f"{ET.said('node_executor').rstrip('.')}: what it measures is not known for this mesh"
    return {"executor_success": True, "executor_output": words, "executor_failed_gate": "", "executor_failure_cause": "",
            "executor_failure_facts": {}, "solvability_failed": False,
            "requirement_caveats": [{"kind": GATE_CONCERN, "gate": NOT_RUN, "words": words, "not_judged": True}]}


def _listed(state: Mapping[str, Any]) -> None:
    """The mesh's own list, which a mesh is packed from and which the last check writes first: as that check left it or, without
    one, from what the build wrote of itself. Nothing is measured for it: a measure may be what ended the program."""
    from meshpipeline.pipeline import delivery_checks as DC
    ws, engine = Path(str(state.get("openfoam_workspace") or "")), str(state.get("engine") or "")
    try:
        if json.loads((ws / "mesh_manifest.json").read_text(encoding="utf-8")):
            return
    except (OSError, ValueError):
        pass
    on = DC.openings_of(state, ws)
    if engine == DC.FEA_ENGINE:
        DC.finalized(ws, on, engine)              # (it reads what the build measured, and measures nothing)
        return
    from meshpipeline.contracts.mesh_units import COMPLETED_MESH_UNIT
    from meshpipeline.engines import size_smoothness
    from meshpipeline.engines.boundary_types import boundary_foam_types, roles_of
    from meshpipeline.engines.manifest import write_manifest
    quality = json.loads((ws / "mesh_quality.json").read_text(encoding="utf-8"))
    flow = str(state.get("flow_topology") or "")
    names: dict[str, list] = {n: [] for n in boundary_foam_types(ws)}
    write_manifest(ws, patch_types=roles_of(ws, engine, names, on.get("intake_patches") or [], internal=flow == "internal"),
                   patch_entities=names, bbox=(0.0,) * 6, mesh_bounds=quality.get("bounds"), mesh_mode=engine,
                   mesh_units=COMPLETED_MESH_UNIT.value, domain=str(state.get("domain") or ""), flow_topology=flow,
                   engine_params=state.get("engine_params") or {}, quality={size_smoothness.QUALITY_KEY: None, **quality})


async def instead(node: str, state: Mapping[str, Any]) -> dict[str, Any] | None:
    """What the run goes on with in place of `node`, when that is the step that ended two workers of it; None: run it. Raises
    StepEndedTwice where the run has nothing to go on with."""
    if not ET.asked(state.get("job_id"), node):
        return None
    if node == "node_repair_inspect":
        return {}
    if node == "node_repair_attempt":
        from meshpipeline.pipeline.repair_attempt import _declined
        return _declined(ET.said(node), outcome="failed", detail={ET.KEY: True})
    if node == "node_executor" and (mesh := _checked(state)) is not None:
        try:
            await asyncio.to_thread(_listed, state)
        except Exception as exc:  # noqa: BLE001 - what cannot be packed is no mesh to hand over: the run ends with the step's name
            logger.exception("the mesh of a run whose last check ended the program twice could not be listed")
            raise ET.StepEndedTwice(node) from exc
        return mesh
    raise ET.StepEndedTwice(node)


__all__ = ["NOT_RUN", "instead"]
